//! Small in-process ABI for the existing account controller. Each returned
//! allocation belongs to this DLL until lb_free_v1 is called once.
use crate::{exclude, rules};
use serde_json::{json, Map, Value};
use std::{
    ffi::{c_char, CStr, CString},
    path::Path,
};

fn valid_id(s: &str) -> bool {
    (1..=32).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit())
}
fn resumable(p: f64, d: f64) -> bool {
    d <= 604800. && p >= 5. && p < d - 5f64.max(0.02 * d)
}
fn playback(q: &Value) -> Result<Value, String> {
    let id = q["id"].as_str().filter(|s| valid_id(s)).ok_or("id")?;
    let now = q["now"].as_f64().ok_or("now")?;
    let limit = q["limit"].as_u64().unwrap_or(512).clamp(1, 512) as usize;
    let input: Value = serde_json::from_str(q["raw"].as_str().unwrap_or("")).unwrap_or_default();
    let mut entries = Vec::new();
    if input["version"] == 1 {
        if let Some(book) = input["entries"].as_object() {
            for (key, row) in book {
                let (Some(p), Some(d), Some(at)) = (
                    row["position"].as_f64(),
                    row["duration"].as_f64(),
                    row["updated_at"].as_f64(),
                ) else {
                    continue;
                };
                if valid_id(key) && resumable(p, d) && (0.0..2592000.0).contains(&(now - at)) {
                    entries.push((
                        key.clone(),
                        json!({"position":p,"duration":d,"updated_at":at}),
                    ));
                }
            }
        }
    }
    entries.sort_by(|a, b| {
        a.1["updated_at"]
            .as_f64()
            .unwrap()
            .total_cmp(&b.1["updated_at"].as_f64().unwrap())
    });
    let mut book: Map<String, Value> = entries
        .drain(entries.len().saturating_sub(limit)..)
        .collect();
    if let Some(update) = q.get("update") {
        let p = update["position"].as_f64().ok_or("position")?;
        let d = update["duration"].as_f64().ok_or("duration")?;
        if !(0.0 <= p && p <= d && d > 0.0 && d <= 604800.) {
            return Err("duration".into());
        }
        book.shift_remove(id);
        if resumable(p, d) {
            book.insert(
                id.into(),
                json!({"position":p,"duration":d,"updated_at":now}),
            );
            if book.len() > limit {
                let oldest = book.keys().next().unwrap().clone();
                book.shift_remove(&oldest);
            }
        }
        Ok(json!({"state":book.get(id),"entries":book}))
    } else {
        Ok(json!({"state":book.get(id)}))
    }
}

fn dispatch(q: Value) -> Result<Value, String> {
    let action = q["op"].as_str().ok_or("operation")?;
    let args = &q["payload"];
    if action == "playback" {
        return playback(args);
    }
    let base = Path::new(q["base"].as_str().ok_or("base")?);
    if !base.is_absolute() {
        return Err("base".into());
    }
    let data = base.join("douyin_data");
    let file = base.join("categories.json");
    let payload = args
        .as_object()
        .ok_or("payload")?
        .clone()
        .into_iter()
        .collect();
    match action {
        "rules" => Ok(Value::Array(rules::state(&data, &file))),
        "preview" => rules::preview(&data, &file, &payload),
        "save" | "delete" => {
            let _guard = lb_core::ledger::lock_ledger_dir(&data)?;
            if let Some(existing) =
                lb_core::jsonio::read_json(&file).map_err(|_| "无法读取分类规则")?
            {
                if !existing["categories"].is_array() {
                    return Err("分类文件格式错误，已保留原文件".into());
                }
            }
            if action == "delete" {
                rules::delete(&data, &file, &args["id"])
            } else {
                rules::save(&data, &file, &payload)
            }
        }
        "exclude" => {
            let tab = args["tab"].as_str().ok_or("tab")?;
            let ids = args["ids"]
                .as_array()
                .filter(|a| (1..=512).contains(&a.len()))
                .ok_or("ids")?;
            let ids = ids
                .iter()
                .map(|id| lb_core::security::aweme_id(id.as_str().unwrap_or_default()))
                .collect::<Result<Vec<_>, _>>()?;
            let n = exclude::edit(
                &data,
                &ids,
                args["author"].as_str().unwrap_or_default(),
                args["desc"].as_str().unwrap_or_default(),
                tab,
                args["undo"] == true,
            )?;
            Ok(json!(n))
        }
        _ => Err("unknown operation".into()),
    }
}

/// # Safety
/// Input must be a valid NUL-terminated UTF-8 JSON buffer for this call.
#[no_mangle]
pub unsafe extern "C" fn lb_call_v1(input: *const c_char) -> *mut c_char {
    if input.is_null() {
        return std::ptr::null_mut();
    }
    let result = std::panic::catch_unwind(|| {
        let bytes = unsafe { CStr::from_ptr(input) }.to_bytes();
        serde_json::from_slice(bytes)
            .map_err(|_| String::from("invalid input"))
            .and_then(dispatch)
    });
    let reply = match result {
        Ok(Ok(value)) => json!({"value":value}),
        Ok(Err(e)) => json!({"error":e}),
        Err(_) => json!({"error":"本地数据处理失败"}),
    };
    CString::new(reply.to_string()).unwrap().into_raw()
}
/// # Safety
/// Pointer must be an unfreed result of lb_call_v1 in this module.
#[no_mangle]
pub unsafe extern "C" fn lb_free_v1(output: *mut c_char) {
    if !output.is_null() {
        drop(unsafe { CString::from_raw(output) })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn resume_boundaries() {
        for (p, d, yes) in [
            (4., 100., false),
            (5., 100., true),
            (95., 100., false),
            (979., 1000., true),
            (980., 1000., false),
        ] {
            let v = playback(&json!({"id":"1","now":1000,"update":{"position":p,"duration":d}}))
                .unwrap();
            assert_eq!(v["state"].is_object(), yes);
        }
    }
    #[test]
    fn abi_rejects_invalid_input() {
        let msg = CString::new("[]").unwrap();
        unsafe {
            let ptr = lb_call_v1(msg.as_ptr());
            assert!(!ptr.is_null());
            assert!(CStr::from_ptr(ptr).to_str().unwrap().contains("error"));
            lb_free_v1(ptr);
        }
    }
}
