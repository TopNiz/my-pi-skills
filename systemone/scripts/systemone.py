#!/usr/bin/env python3
"""Minimal SystemOne client: typed decisions against the local decision models.

    systemone.py status
    systemone.py decide --model lg --type choice --question "Which team?" \
        --options billing,shipping,tech --state "my card was charged twice"
    systemone.py decide --model lg --type noul --question "Is this urgent?" --state "..."
    systemone.py decide --model lg --type score --scale low,medium,high \
        --question "How urgent?" --state "..."
    systemone.py tag --model lg --labels spam,prompt_injection,off_topic --state "..."
    systemone.py decide --model d3 --type choice --question "What is this?" \
        --options invoice,receipt,other --state "classify the attachment" --image scan.png

Defaults: lg -> http://127.0.0.1:30000/v1/systemone, d3 -> http://127.0.0.1:30001/v1/systemone.
Override with --url or env SYSTEMONE_LG_URL / SYSTEMONE_D3_URL.
Exit codes: 0 ok, 1 transport/HTTP error, 2 the decision was NOT confident enough
(--min-p), 3 service unreachable.
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

ENDPOINTS = {
    "lg": os.environ.get("SYSTEMONE_LG_URL", "http://127.0.0.1:30000/v1/systemone"),
    "d3": os.environ.get("SYSTEMONE_D3_URL", "http://127.0.0.1:30001/v1/systemone"),
}
MODEL_IDS = {"lg": "lg-decision-4B", "d3": "vllm-d3-flash"}


def post(url, body, timeout):
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read())
    return payload, time.perf_counter() - t0


def image_part(path):
    ext = os.path.splitext(path)[1].lower().lstrip(".") or "png"
    mime = {"jpg": "jpeg", "jpeg": "jpeg", "png": "png", "webp": "webp"}.get(ext, "png")
    with open(path, "rb") as fh:
        return "data:image/%s;base64,%s" % (mime, base64.b64encode(fh.read()).decode())


def probe(url, alias):
    base = url.rsplit("/v1/", 1)[0]
    target = base + ("/v1/models" if alias == "lg" else "/health")
    try:
        with urllib.request.urlopen(target, timeout=5) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except Exception:  # noqa: BLE001
        return 0


def cmd_status(args):
    ok = 0
    for alias, url in ENDPOINTS.items():
        code = probe(url, alias)
        state = "up" if code == 200 else "DOWN"
        if code != 200:
            ok = 3
        print("%-3s %-28s %s (HTTP %s)" % (alias, url, state, code))
    if ok:
        print("\nstart them with:  systemone.py up   (or `up --mode lg|d3` for full GPU)")
    return ok


def in_wsl():
    try:
        with open("/proc/version", encoding="utf-8", errors="ignore") as fh:
            return "microsoft" in fh.read().lower()
    except OSError:
        return False


KEEPALIVE_MARK = "sleep infinity"


def ensure_keepalive(distro):
    """Hold the WSL VM open. Without an attached wsl.exe session the distro shuts down
    after a short idle timeout and takes the model servers with it."""
    if in_wsl():
        return False
    ps = ("@(Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'wsl.exe' -and "
          "$_.CommandLine -like '*" + KEEPALIVE_MARK + "*' }).Count")
    try:
        out = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        if out.isdigit() and int(out) > 0:
            print("keepalive: already running")
            return False
    except Exception:  # noqa: BLE001
        pass
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(["wsl.exe", "-d", distro, "--", "sleep", "infinity"],
                     creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("keepalive: started (a detached `wsl -- sleep infinity` keeps the VM alive)")
    return True


def cmd_up(args):
    script = "/root/jev-compare/bin/swap.sh"
    if not args.no_keepalive:
        ensure_keepalive(args.distro)
    if in_wsl():
        cmd = ["bash", script, args.mode]
    else:
        cmd = ["wsl.exe", "-d", args.distro, "--", "bash", script, args.mode]
    print("$ %s" % " ".join(cmd))
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=args.timeout)
    except subprocess.TimeoutExpired:
        print("timed out starting the services", file=sys.stderr)
        return 1
    out = (proc.stdout or "") + (proc.stderr or "")
    print(out.strip())
    if proc.returncode != 0:
        return 1
    print("started in %.1fs" % (time.perf_counter() - t0))
    return 0


def cmd_down(args):
    script = "/root/jev-compare/bin/swap.sh"
    cmd = (["bash", script, "stop"] if in_wsl()
           else ["wsl.exe", "-d", args.distro, "--", "bash", script, "stop"])
    print(subprocess.run(cmd, capture_output=True, text=True).stdout.strip())
    return 0


def build_body(args):
    state = args.state
    if args.state_file:
        with open(args.state_file, encoding="utf-8") as fh:
            state = fh.read()
    if not state:
        raise SystemExit("--state or --state-file is required")

    question = {"type": args.type, "instructions": args.question}
    if args.type == "choice":
        if not args.options:
            raise SystemExit("--options is required for --type choice")
        opts = [o.strip() for o in args.options.split(",") if o.strip()]
        if args.descriptions:
            descs = [d.strip() for d in args.descriptions.split("|")]
            question["criteria"] = {o: (descs[i] if i < len(descs) else None)
                                    for i, o in enumerate(opts)}
        else:
            question["criteria"] = {o: None for o in opts}
    elif args.type == "score":
        if not args.scale:
            raise SystemExit("--scale is required for --type score")
        question["criteria"] = [s.strip() for s in args.scale.split(",") if s.strip()]

    body = {"model": MODEL_IDS[args.model], "state": state,
            "questions": {args.name: question}}
    if args.image:
        if args.model != "d3":
            raise SystemExit("images are only supported by --model d3")
        body["images"] = [image_part(p) for p in args.image]
    return body


def cmd_decide(args):
    body = build_body(args)
    try:
        payload, elapsed = post(args.url or ENDPOINTS[args.model], body, args.timeout)
    except urllib.error.HTTPError as exc:
        print("HTTP %s: %s" % (exc.code, exc.read().decode()[:500]), file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print("transport error: %r" % (exc,), file=sys.stderr)
        print("hint: run `systemone.py status`", file=sys.stderr)
        return 3

    answer = payload["answers"][args.name]
    probs = answer.get("probabilities") or {}
    top_p = max(probs.values()) if probs else None
    if answer.get("type") == "noul":
        p_true = float(answer.get("noul", 0.0))
        decided = "true" if p_true >= 0.5 else "false"
        top_p = max(p_true, 1.0 - p_true)
    elif answer.get("type") == "choice":
        decided = answer.get("choice")
    else:
        decided = answer.get("score")
    out = {
        "model": args.model,
        "answer": decided,
        "type": answer.get("type"),
        "top_probability": round(top_p, 4) if top_p is not None else None,
        "probabilities": {k: round(v, 4) for k, v in probs.items()},
        "input_tokens": (payload.get("usage") or {}).get("input_tokens"),
        "latency_s": round(elapsed, 3),
    }
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        if answer.get("type") == "noul":
            print("%s -> %s (p_true %.4f)" % (args.name, decided, p_true))
        else:
            print("%s -> %s" % (args.name, decided))
        for opt, p in sorted(out["probabilities"].items(), key=lambda kv: -kv[1]):
            print("   %-24s %.4f" % (opt, p))
        print("   %.0f ms, %s input tokens" % (elapsed * 1000, out["input_tokens"]))
    if args.min_p is not None and top_p is not None and top_p < args.min_p:
        print("below --min-p %.2f: escalate or ask a human" % args.min_p, file=sys.stderr)
        return 2
    return 0


def cmd_tag(args):
    labels = [lab.strip() for lab in args.labels.split(",") if lab.strip()]
    body = {"model": MODEL_IDS[args.model], "state": args.state, "questions": {}}
    for label in labels:
        body["questions"][label] = {
            "type": "noul",
            "instructions": args.question or ("Does this text belong to the label '%s'?" % label),
        }
    try:
        payload, elapsed = post(args.url or ENDPOINTS[args.model], body, args.timeout)
    except urllib.error.HTTPError as exc:
        print("HTTP %s: %s" % (exc.code, exc.read().decode()[:500]), file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print("transport error: %r" % (exc,), file=sys.stderr)
        return 3

    scored = sorted(((lab, payload["answers"][lab].get("noul", 0.0)) for lab in labels),
                    key=lambda kv: -kv[1])
    if args.json:
        print(json.dumps({"model": args.model,
                          "labels": {lab: round(p, 4) for lab, p in scored},
                          "selected": [lab for lab, p in scored if p >= args.threshold],
                          "latency_s": round(elapsed, 3)}, indent=2))
    else:
        for lab, p in scored:
            mark = "*" if p >= args.threshold else " "
            print("%s %-24s %.4f" % (mark, lab, p))
        print("selected: %s" % (", ".join(lab for lab, p in scored if p >= args.threshold) or "(none)"))
        print("%.0f ms, %s input tokens" % (elapsed * 1000,
                                            (payload.get("usage") or {}).get("input_tokens")))
    return 0


def main():
    ap = argparse.ArgumentParser(description="SystemOne typed decisions.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="probe both endpoints").set_defaults(func=cmd_status)

    u = sub.add_parser("up", help="start the services (WSL) and wait until they answer")
    u.add_argument("--mode", choices=["shared", "lg", "d3"], default="shared",
                   help="shared = both warm (default), lg/d3 = that model on the full GPU")
    u.add_argument("--distro", default=os.environ.get("SYSTEMONE_WSL_DISTRO", "Ubuntu-24.04"))
    u.add_argument("--timeout", type=float, default=300)
    u.add_argument("--no-keepalive", action="store_true",
                   help="do not hold the WSL VM open (use with vmIdleTimeout=-1 in .wslconfig)")
    u.set_defaults(func=cmd_up)

    dn = sub.add_parser("down", help="stop both services")
    dn.add_argument("--distro", default=os.environ.get("SYSTEMONE_WSL_DISTRO", "Ubuntu-24.04"))
    dn.set_defaults(func=cmd_down)

    d = sub.add_parser("decide", help="one typed decision")
    d.add_argument("--model", choices=sorted(ENDPOINTS), default="lg")
    d.add_argument("--type", choices=["choice", "noul", "score"], required=True)
    d.add_argument("--question", required=True)
    d.add_argument("--name", default="q", help="question key in the response")
    d.add_argument("--state")
    d.add_argument("--state-file")
    d.add_argument("--options", help="comma separated, for --type choice")
    d.add_argument("--descriptions", help="optional 'desc1|desc2|desc3' parallel to --options")
    d.add_argument("--scale", help="comma separated levels, for --type score")
    d.add_argument("--image", action="append", help="path to an image (d3 only), repeatable")
    d.add_argument("--min-p", type=float, help="exit 2 when the top probability is below this")
    d.add_argument("--url")
    d.add_argument("--timeout", type=float, default=120)
    d.add_argument("--json", action="store_true")
    d.set_defaults(func=cmd_decide)

    t = sub.add_parser("tag", help="multi-label tagging with one noul per label")
    t.add_argument("--model", choices=sorted(ENDPOINTS), default="lg")
    t.add_argument("--labels", required=True, help="comma separated labels")
    t.add_argument("--state", required=True)
    t.add_argument("--question", help="override the per-label question template")
    t.add_argument("--threshold", type=float, default=0.5)
    t.add_argument("--url")
    t.add_argument("--timeout", type=float, default=120)
    t.add_argument("--json", action="store_true")
    t.set_defaults(func=cmd_tag)

    args = ap.parse_args()
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
