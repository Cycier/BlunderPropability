"""Take a screenshot of the running dashboard with headless Chrome (a development aid).

    python -m demo.tools.screenshot out.png --wait 6 --width 1920 --height 1080 [--keys d,z]

Chrome is driven through its DevTools protocol so the page can run for real seconds (the stage is
fed by a live event stream) before the picture is taken.
"""
import argparse
import asyncio
import base64
import json
import subprocess
import tempfile
import time
import urllib.request

import websockets

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


async def capture(url, out, width, height, wait, keys, port, evaluate=None):
    with tempfile.TemporaryDirectory() as profile:
        chrome = subprocess.Popen(
            [CHROME, "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
             f"--window-size={width},{height}", "--hide-scrollbars", "--no-first-run", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            target = None
            for _ in range(50):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json") as response:
                        pages = [t for t in json.load(response) if t.get("type") == "page"]
                    if pages:
                        target = pages[0]
                        break
                except OSError:
                    pass
                time.sleep(0.2)
            if target is None:
                raise RuntimeError("Chrome did not start")

            async with websockets.connect(target["webSocketDebuggerUrl"], max_size=50_000_000) as socket:
                counter = 0
                console = []

                async def send(method, **params):
                    nonlocal counter
                    counter += 1
                    await socket.send(json.dumps({"id": counter, "method": method, "params": params}))
                    while True:
                        message = json.loads(await socket.recv())
                        if message.get("method") in ("Runtime.consoleAPICalled", "Runtime.exceptionThrown"):
                            console.append(message["params"])
                        if message.get("id") == counter:
                            return message.get("result", {})

                await send("Runtime.enable")
                await send("Emulation.setDeviceMetricsOverride", width=width, height=height,
                           deviceScaleFactor=1, mobile=False)
                await send("Page.navigate", url=url)
                await asyncio.sleep(wait)
                for key in keys:
                    await send("Input.dispatchKeyEvent", type="keyDown", key=key, text=key)
                    await send("Input.dispatchKeyEvent", type="keyUp", key=key)
                    await asyncio.sleep(0.6)
                if evaluate:
                    result = await send("Runtime.evaluate", expression=evaluate, awaitPromise=True, returnByValue=True)
                    print("evaluate:", json.dumps(result.get("result", {}).get("value"), indent=1)[:4000])
                    await asyncio.sleep(0.6)
                shot = await send("Page.captureScreenshot", format="png")
                with open(out, "wb") as handle:
                    handle.write(base64.b64decode(shot["data"]))
                for entry in console:
                    if "exceptionDetails" in entry:
                        details = entry["exceptionDetails"]
                        print("PAGE ERROR:", details.get("text"), (details.get("exception") or {}).get("description", "")[:500])
                    elif entry.get("type") in ("error", "warning"):
                        print("PAGE CONSOLE:", entry.get("type"), [a.get("value") for a in entry.get("args", [])])
        finally:
            chrome.terminate()
            chrome.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("out")
    parser.add_argument("--url", default="http://127.0.0.1:8000/")
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--wait", type=float, default=4.0)
    parser.add_argument("--keys", default="", help="comma-separated keys to press before the screenshot")
    parser.add_argument("--port", type=int, default=9333)
    parser.add_argument("--evaluate", default=None, help="JavaScript to run before the screenshot")
    args = parser.parse_args()
    keys = [key for key in args.keys.split(",") if key]
    asyncio.run(capture(args.url, args.out, args.width, args.height, args.wait, keys, args.port, args.evaluate))
    print("saved", args.out)


if __name__ == "__main__":
    main()
