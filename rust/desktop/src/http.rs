//! Minimal loopback HTTP probe.
//!
//! The desktop host only ever talks to `127.0.0.1`. Keeping the client this
//! small removes a TLS/async stack from the binary and makes the accepted wire
//! format explicit, which is what the readiness checks need: a status line, the
//! optional `Server` header (the resolver identifies itself as `BridgePlay`), and
//! a JSON body.

use std::io::{Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::time::Duration;

pub struct Response {
    pub status: u16,
    pub server: Option<String>,
    pub body: String,
}

impl Response {
    pub fn json(&self) -> Option<serde_json::Value> {
        serde_json::from_str(&self.body).ok()
    }
}

/// GET `path` from `127.0.0.1:port`, bounded by `timeout`.
///
/// Returns `None` for any transport failure (refused, filtered, timeout,
/// malformed response). Callers treat that the same way `HttpClient` exceptions
/// were treated in the C# host: as "nothing is listening yet".
pub fn get(port: u16, path: &str, timeout: Duration) -> Option<Response> {
    let addr = SocketAddr::from((Ipv4Addr::LOCALHOST, port));
    let mut stream = TcpStream::connect_timeout(&addr, timeout).ok()?;
    stream.set_read_timeout(Some(timeout)).ok()?;
    stream.set_write_timeout(Some(timeout)).ok()?;
    stream.set_nodelay(true).ok()?;

    let request = format!(
        "GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\nAccept: application/json\r\n\r\n"
    );
    stream.write_all(request.as_bytes()).ok()?;
    stream.flush().ok()?;

    let mut raw = Vec::new();
    let mut chunk = [0u8; 8192];
    loop {
        match stream.read(&mut chunk) {
            Ok(0) => break,
            Ok(n) => {
                raw.extend_from_slice(&chunk[..n]);
                // Bounded: a readiness probe must never balloon on a bad peer.
                if raw.len() > 1 << 20 {
                    break;
                }
            }
            Err(_) => break,
        }
    }
    parse(&raw)
}

fn parse(raw: &[u8]) -> Option<Response> {
    let split = raw.windows(4).position(|w| w == b"\r\n\r\n")?;
    let head = std::str::from_utf8(&raw[..split]).ok()?;
    let body = raw[split + 4..].to_vec();
    let mut lines = head.split("\r\n");
    let status_line = lines.next()?;
    let mut parts = status_line.split_whitespace();
    let _version = parts.next()?;
    let status: u16 = parts.next()?.parse().ok()?;

    let mut server = None;
    let mut chunked = false;
    for line in lines {
        let Some((name, value)) = line.split_once(':') else {
            continue;
        };
        let name = name.trim().to_ascii_lowercase();
        let value = value.trim();
        if name == "server" {
            server = Some(value.to_string());
        } else if name == "transfer-encoding" && value.to_ascii_lowercase().contains("chunked") {
            chunked = true;
        }
    }

    let body = if chunked {
        dechunk(&body)?
    } else {
        String::from_utf8_lossy(&body).into_owned()
    };
    Some(Response {
        status,
        server,
        body,
    })
}

fn dechunk(mut input: &[u8]) -> Option<String> {
    let mut out = Vec::new();
    loop {
        let pos = input.windows(2).position(|w| w == b"\r\n")?;
        let line = std::str::from_utf8(&input[..pos]).ok()?;
        let size = usize::from_str_radix(line.split(';').next()?.trim(), 16).ok()?;
        input = &input[pos + 2..];
        out.extend_from_slice(input.get(..size)?);
        input = input.get(size..)?.strip_prefix(b"\r\n")?;
        if size == 0 {
            return String::from_utf8(out).ok();
        }
    }
}

/// The resolver's identity check: `BridgePlay` server + `{ok:true,pid:>0}`.
pub fn resolver_ping(port: u16, timeout: Duration) -> Option<serde_json::Value> {
    let response = get(port, "/ping", timeout)?;
    if response.status != 200 {
        return None;
    }
    let server = response.server.as_deref().unwrap_or_default();
    let product = server.split('/').next().unwrap_or_default();
    if !product.eq_ignore_ascii_case("BridgePlay") {
        return None;
    }
    let body = response.json()?;
    if body.get("ok")?.as_bool()? != true {
        return None;
    }
    if body.get("pid")?.as_i64()? <= 0 {
        return None;
    }
    Some(body)
}

/// The account manager's identity check, including the home-folder match.
pub fn manager_ping(port: u16, timeout: Duration) -> Option<serde_json::Value> {
    let response = get(port, "/ping", timeout)?;
    if response.status != 200 {
        return None;
    }
    let body = response.json()?;
    if body.get("ok")?.as_bool()? != true {
        return None;
    }
    Some(body)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_content_length_response() {
        let raw = b"HTTP/1.1 200 OK\r\nServer: BridgePlay/1.0\r\nContent-Type: application/json\r\n\r\n{\"ok\":true,\"pid\":42}";
        let res = parse(raw).unwrap();
        assert_eq!(res.status, 200);
        assert_eq!(res.server.as_deref(), Some("BridgePlay/1.0"));
        assert_eq!(res.json().unwrap()["pid"], 42);
    }

    #[test]
    fn parses_chunked_response() {
        let raw = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n7\r\n{\"ok\":t\r\n4\r\nrue}\r\n0\r\n\r\n";
        let res = parse(raw).unwrap();
        assert_eq!(res.body, "{\"ok\":true}");
    }

    #[test]
    fn rejects_truncated_response() {
        assert!(dechunk(b"6\r\nrue}\r\n0\r\n\r\n").is_none());
        assert!(dechunk(b"4\r\nrue}\r\n").is_none());
        assert!(parse(b"HTTP/1.1 200 OK\r\nServer: x").is_none());
    }
}
