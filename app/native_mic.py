"""Native (WASAPI) microphone capture for sing & record.

Port of sign_record native-microphone-server.mjs. The capture program
(workers/native/native_microphone.py, engine environment) writes one JSON
header line and then raw float32 mono PCM at 48 kHz on stdout. Speaker
monitoring commands go to its stdin; acknowledgements and capture diagnostics
come back on stderr, so commands never share the PCM pipe.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import threading
import time
import uuid
from typing import Any

from fastapi.responses import JSONResponse, StreamingResponse

from .childenv import child_env
from .context import Context

NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
HEADER_TIMEOUT_S = 25   # how long the capture may take to say what it opened


def _json(code: int, data: dict[str, Any]) -> JSONResponse:
    return JSONResponse(data, status_code=code)


class MonitorControl:
    def __init__(self, proc: subprocess.Popen, on_capture):
        self.proc = proc
        self.on_capture = on_capture
        self.sequence = -1
        self.closed = False
        self.state: dict[str, Any] = {"state": "off", "sequence": -1}
        self.pending: dict[int, dict[str, Any]] = {}
        self.cv = threading.Condition()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            for raw in self.proc.stderr:
                if len(raw) > 4096:
                    continue
                try:
                    msg = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("capture") is True:
                    self.on_capture(msg)
                    continue
                with self.cv:
                    if msg.get("monitor") is not True or msg.get("sequence") != self.sequence:
                        continue
                    self.state = {"state": msg.get("state"), "sequence": self.sequence,
                                  "error": msg.get("error") if isinstance(msg.get("error"), str) else ""}
                    if self.state["state"] == "starting":
                        continue
                    p = self.pending.pop(self.sequence, None)
                    if p:
                        p["result"] = self.state
                        self.cv.notify_all()
        except (OSError, ValueError):
            pass
        finally:
            self.close()

    def close(self) -> None:
        with self.cv:
            if self.closed:
                return
            self.closed = True
            for p in self.pending.values():
                p["error"] = "本機收音已停止。"
            self.pending.clear()
            self.cv.notify_all()

    def _write(self, value: dict[str, Any]) -> None:
        try:
            self.proc.stdin.write((json.dumps(value) + "\n").encode())
            self.proc.stdin.flush()
        except (OSError, ValueError):
            self.close()

    def command(self, value: dict[str, Any]) -> dict[str, Any]:
        with self.cv:
            if self.closed:
                raise RuntimeError("本機收音已停止。")
            if value["action"] == "keepalive":
                if value["sequence"] != self.sequence:
                    raise RuntimeError("監聽設定已更新。")
                self._write(value)
                return self.state
            if value["sequence"] <= self.sequence:
                raise RuntimeError("監聽設定已更新。")
            self.sequence = value["sequence"]
            for p in self.pending.values():
                p["error"] = "監聽設定已更新。"
            self.pending.clear()
            entry: dict[str, Any] = {}
            self.pending[self.sequence] = entry
            self._write(value)
            deadline = time.monotonic() + 5
            while "result" not in entry and "error" not in entry:
                left = deadline - time.monotonic()
                if left <= 0:
                    self.pending.pop(self.sequence, None)
                    # A delayed device open must never produce sound after an apparent failed start.
                    self.sequence += 1
                    self._write({"action": "set", "sequence": self.sequence, "enabled": False, "deviceId": "", "volume": 0})
                    raise RuntimeError("喇叭輸出啟動逾時，請停止收音後重試。")
                self.cv.wait(left)
            if "error" in entry:
                raise RuntimeError(entry["error"])
            if entry["result"].get("state") == "error":
                raise RuntimeError(entry["result"].get("error") or "喇叭輸出失敗。")
            return entry["result"]


class NativeMicrophone:
    OPEN_GRACE_S = 15.0   # a stream nobody started reading this long after it opened is stopped

    def __init__(self, ctx: Context):
        self.ctx = ctx
        self.state: dict[str, Any] = {"active": None}
        self.script = str(ctx.paths.workers / "native" / "native_microphone.py")
        self.log_file = ctx.paths.logs / "native-capture.jsonl"
        self.log_lock = threading.Lock()
        # every capture process started by this server, to report ones still alive when a new capture opens
        self.procs: list[dict[str, Any]] = []

    def _args(self, *extra: str) -> list[str]:
        return [self.ctx.python("engine"), "-X", "utf8", self.script, *extra]

    def _env(self) -> dict[str, str]:
        return child_env(self.ctx.paths)

    def _log(self, capture_id: str, event: dict[str, Any]) -> None:
        try:
            with self.log_lock:
                self.log_file.parent.mkdir(parents=True, exist_ok=True)
                if self.log_file.exists() and self.log_file.stat().st_size > 1024 * 1024:
                    os.replace(self.log_file, self.log_file.with_name("native-capture.previous.jsonl"))
                with open(self.log_file, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "captureId": capture_id, **event}) + "\n")
        except OSError:
            pass

    def list_devices(self, flag: str):
        try:
            res = subprocess.run(self._args(flag), capture_output=True, timeout=20, env=self._env(),
                                 cwd=str(self.ctx.paths.workers / "native"), creationflags=NO_WINDOW)
            if res.returncode != 0:
                raise RuntimeError(res.stderr[-400:])
            return json.loads(res.stdout.decode("utf-8"))
        except Exception:  # noqa: BLE001
            return _json(503, {"error": "本機音訊元件尚未就緒，請重新執行 install.bat。"})

    def monitor(self, value: dict[str, Any]):
        seq = value.get("sequence")
        if (not isinstance(seq, int) or isinstance(seq, bool) or seq < 0 or value.get("action") not in ("set", "keepalive")
                or (value.get("action") == "set" and (not isinstance(value.get("enabled"), bool)
                                                      or not isinstance(value.get("deviceId"), str)
                                                      or len(value["deviceId"]) > 512
                                                      or not isinstance(value.get("volume"), (int, float))
                                                      or not 0 <= value["volume"] <= 1))):
            return _json(400, {"error": "Invalid monitor control"})
        op = self.state["active"]
        if not op or value.get("captureId") != op["id"]:
            return _json(409, {"error": "這次收音已停止，請重新開啟麥克風。"})
        try:
            return op["monitor"].command(value)
        except RuntimeError as exc:
            return _json(409, {"error": str(exc)})

    async def stream(self, device_id: str):
        if len(device_id) > 512:
            return _json(400, {"error": "Invalid microphone"})
        old = self.state["active"]
        if old and old.get("phase") == "opening":
            # [SIGN2MV] a capture that never reached the page (reloaded or closed while it was opening) used to
            # keep the microphone, and every later request got 409 until SIGN2MV was restarted
            old["stop"]()
        elif old:
            return _json(409, {"error": "本機麥克風已被另一個分頁使用，請先停止該頁收音。"})
        args = self._args("--device", device_id)
        try:
            proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    env=self._env(), cwd=str(self.ctx.paths.workers / "native"), creationflags=NO_WINDOW)
        except OSError:
            return _json(503, {"error": "本機收音程式無法啟動。"})
        capture_id = str(uuid.uuid4())
        opened = time.monotonic()
        op: dict[str, Any] = {"id": capture_id, "proc": proc, "phase": "opening"}
        op["monitor"] = MonitorControl(proc, lambda e: self._log(capture_id, e))
        self.state["active"] = op
        # [SIGN2MV] diagnostics: capture processes of earlier captures that are still running
        self.procs = [p for p in self.procs if p["proc"].poll() is None]
        self._log(capture_id, {"event": "stream-open", "pid": proc.pid, "leftover": [
            {"captureId": p["id"], "pid": p["proc"].pid, "ageSeconds": round(opened - p["opened"], 1)} for p in self.procs]})
        self.procs.append({"id": capture_id, "proc": proc, "opened": opened})
        # packet timing on both sides: reading the capture process (pump) and handing data to the page (body).
        # The page's reserve is 120 ms, so any gap past 100 ms is logged (the first 20 of each side).
        stats: dict[str, Any] = {"bytes": 0, "reads": 0, "firstData": None, "readGapMax": 0.0, "readGapAt": None,
                                 "sendGapMax": 0.0, "sendGapAt": None, "queueMax": 0, "slowReads": 0, "slowSends": 0,
                                 "pumpError": None}

        def slow(side: str, gap: float, at: float) -> None:
            key = "slowReads" if side == "read" else "slowSends"
            stats[key] += 1
            if stats[key] <= 20:
                self._log(capture_id, {"event": "slow-" + side, "gapMs": round(gap * 1000), "atSeconds": round(at, 2)})

        def stop() -> None:
            op["phase"] = "stopped"
            op["monitor"].close()
            try:
                proc.kill()
                proc.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                pass
            if self.state["active"] is op:
                self.state["active"] = None

        op["stop"] = stop
        loop = asyncio.get_running_loop()
        try:
            header = await loop.run_in_executor(None, self._read_header, proc)
        except BaseException:   # the request was cancelled (page reloaded or closed) while the capture opened
            stop()
            raise
        if isinstance(header, str):
            stop()
            return _json(503, {"error": header})
        if op["phase"] != "opening":   # replaced by a newer request meanwhile
            return _json(409, {"error": "本機收音已由較新的請求接手。"})
        meta, rest = header
        queue: asyncio.Queue = asyncio.Queue(maxsize=256)

        def pump() -> None:
            last = None
            try:
                while True:
                    chunk = proc.stdout.read1(65536) if hasattr(proc.stdout, "read1") else proc.stdout.read(4096)
                    if not chunk:
                        break
                    now = time.monotonic()
                    stats["bytes"] += len(chunk)
                    stats["reads"] += 1
                    if stats["firstData"] is None:
                        stats["firstData"] = round(now - opened, 2)
                    elif now - last > stats["readGapMax"]:
                        stats["readGapMax"], stats["readGapAt"] = now - last, round(now - opened, 2)
                    if last is not None and now - last > .1:
                        slow("read", now - last, now - opened)
                    last = now
                    asyncio.run_coroutine_threadsafe(queue.put(chunk), loop).result(timeout=10)
            except Exception as exc:  # noqa: BLE001
                stats["pumpError"] = f"{type(exc).__name__}: {exc}"[:200]
            finally:
                try:
                    asyncio.run_coroutine_threadsafe(queue.put(None), loop)
                except RuntimeError:
                    pass

        threading.Thread(target=pump, daemon=True).start()
        # If the page is gone before the stream starts, the body below never runs and its cleanup never
        # happens: stop the capture when nothing has started reading it shortly after.
        loop.call_later(self.OPEN_GRACE_S, lambda: op["phase"] == "opening" and stop())

        async def body():
            reason, sent = "client-closed", None
            op["phase"] = "streaming"
            try:
                yield (json.dumps({**meta, "captureId": capture_id}) + "\n").encode()
                if rest:
                    yield rest
                while True:
                    try:
                        chunk = await asyncio.wait_for(queue.get(), timeout=5)
                    except asyncio.TimeoutError:
                        reason = "stalled-5s"
                        break  # capture stream stalled
                    if chunk is None:
                        reason = "process-ended"
                        break
                    stats["queueMax"] = max(stats["queueMax"], queue.qsize() + 1)
                    now = time.monotonic()
                    if sent is not None:
                        if now - sent > stats["sendGapMax"]:
                            stats["sendGapMax"], stats["sendGapAt"] = now - sent, round(now - opened, 2)
                        if now - sent > .1:
                            slow("send", now - sent, now - opened)
                    sent = now
                    yield chunk
            except Exception as exc:  # noqa: BLE001
                reason = f"error {type(exc).__name__}"
                raise
            finally:
                exit_code = proc.poll()
                stop()
                self._log(capture_id, {"event": "stream-end", "reason": reason, "exitCode": exit_code,
                                       "seconds": round(time.monotonic() - opened, 2),
                                       **{k: (round(v, 3) if isinstance(v, float) else v) for k, v in stats.items()}})

        return StreamingResponse(body(), media_type="application/octet-stream",
                                 headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @staticmethod
    def _read_header(proc: subprocess.Popen):
        buf = b""
        late = threading.Event()

        def give_up() -> None:   # the read below waits for as long as the capture says nothing; ending it ends the read
            late.set()
            try:
                proc.kill()
            except OSError:
                pass

        timer = threading.Timer(HEADER_TIMEOUT_S, give_up)
        timer.daemon = True
        timer.start()
        try:
            return NativeMicrophone._parse_header(proc, buf, late)
        finally:
            timer.cancel()

    @staticmethod
    def _parse_header(proc: subprocess.Popen, buf: bytes, late: threading.Event):
        while b"\n" not in buf:
            chunk = proc.stdout.read1(4096) if hasattr(proc.stdout, "read1") else proc.stdout.read(1)
            if late.is_set():
                return "本機麥克風啟動逾時，請確認 Windows 麥克風權限。"
            if not chunk:
                return "本機收音已中斷，請重新開啟。"
            buf += chunk
            if len(buf) > 4096 and b"\n" not in buf:
                return "本機收音回應不正確。"
        line, rest = buf.split(b"\n", 1)
        try:
            meta = json.loads(line)
            if meta.get("sampleRate") != 48000 or meta.get("channels") != 1 or not isinstance(meta.get("label"), str):
                raise ValueError
        except ValueError:
            return "本機收音格式不正確。"
        return meta, rest
