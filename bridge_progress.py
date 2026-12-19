"""把「更新跑到哪一步了」变成一张图，给开着的 Bridge 页面看。

页面在 file:// 下读不了任何数据文件（fetch/XHR 会被 CORS 拒，Firefox 更把每个文件
当独立源），但 **<img> 能加载、而且 naturalWidth/Height 读得到** —— 跟 stamp.png
是同一招。所以把「阶段 + 计数」编码进 progress.png 的宽高：

    n = stage * 20000 + min(value, 19999)        （最大 7*20000+19999 = 159999）
    w = 100 + n % 400 ,  h = 100 + (n // 400) % 400

stage:
    0 空闲 / 跑完          1 验证登录态        2 抓收藏
    3 抓喜欢               4 补封面 + 重建页面  5 出错（看 update.log）
    6 被限流，正在等待恢复
value: 该阶段已处理条数 / 张数（没有就给 0，页面按"进度未知"显示流动条）

**页面仍然一个文件都不写**（用户三条硬约束之一，没变）：这张图是**脚本写、页面只读**，
页面里没有任何落盘动作，也仍然不存浏览状态。

CLI（给 update.ps1 用）:
    venv\\Scripts\\python.exe bridge_progress.py set 2 120   # 阶段 2，已 120 条
    venv\\Scripts\\python.exe bridge_progress.py clear       # 跑完 / 空闲
"""
import json
import os
import time
import uuid
import struct
import sys
import zlib
from pathlib import Path

from bridge_paths import DATA, ACCOUNT
PROGRESS = DATA / "progress.png"

STAGE_IDLE = 0
STAGE_SESSION = 1
STAGE_FAV = 2
STAGE_LIKE = 3
STAGE_REBUILD = 4
STAGE_ERROR = 5
STAGE_LIMITED = 6     # 被限流，在等阶梯恢复（喜欢页那套 60/120/300/600 秒）
VALUE_MAX = 19999


def _png(w, h):
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


def set_stage(stage, value=0, message=None, *, data=None, account=None):
    """写进度图。**永不抛异常** —— 进度是锦上添花，绝不能因为它弄挂一次抓取。"""
    data_dir = DATA if data is None else Path(data)
    progress_path = PROGRESS if data is None else data_dir / "progress.png"
    owner = ACCOUNT if account is None else account
    try:
        n = (max(0, min(7, int(stage))) * 20000
             + max(0, min(VALUE_MAX, int(value))))
        w, h = 100 + n % 400, 100 + (n // 400) % 400
        data_dir.mkdir(exist_ok=True)
        tmp = data_dir / "progress.tmp.png"
        tmp.write_bytes(_png(w, h))
        # 原子替换：页面每 2 秒来读一次，绝不能读到一张写了一半的图
        os.replace(tmp, progress_path)
    except Exception:
        pass
    # Parallel structured channel; failure must never interrupt collection/PNG.
    temporary = None
    try:
        stage = max(0, min(7, int(stage)))
        now = time.time()
        path = data_dir / 'progress.json'
        previous = {}
        try:
            previous = json.loads(path.read_text('utf-8'))
        except (OSError, ValueError):
            pass
        started = previous.get('started_at', now) if isinstance(previous, dict) else now
        if not isinstance(started, (int, float)) or started > now or now - started > 86400:
            started = now
        previous_stage = previous.get('stage') if isinstance(previous, dict) else None
        previous_state = previous.get('state') if isinstance(previous, dict) else None
        # A finished/failed previous round is terminal; the next round starts fresh.
        if previous_stage in (0, 5) or previous_state in ('complete', 'failed'):
            started = now
        labels = {0: '同步完成', 1: '验证登录状态', 2: '同步收藏', 3: '同步喜欢',
                  4: '补封面与生成页面', 5: '同步出错，请查看更新日志', 6: '限流等待恢复'}
        state = {'version': 1, 'account': owner, 'stage': stage,
                 'state': 'complete' if stage == 0 else 'failed' if stage == 5 else 'running',
                 'count': max(0, int(value)), 'started_at': started, 'updated_at': now,
                 'elapsed_seconds': round(now - started, 2),
                 'message': str(message or labels.get(stage, '正在更新'))[:240]}
        data_dir.mkdir(exist_ok=True, parents=True)
        temporary = path.with_name('.progress-' + uuid.uuid4().hex + '.tmp')
        with temporary.open('w', encoding='utf-8') as stream:
            json.dump(state, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        pass
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def clear(*, data=None, account=None):
    """跑完（含出错后收工）→ 页面看到 stage 0 就知道这轮结束了。"""
    set_stage(STAGE_IDLE, 0, data=data, account=account)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args or args[0] not in ("set", "clear"):
        print(__doc__)
        raise SystemExit(2)
    if args[0] == "clear":
        clear()
        print("progress: idle")
    else:
        val = int(args[2]) if len(args) > 2 else 0
        set_stage(int(args[1]), val)
        print("progress: stage={} value={}".format(args[1], val))
