"""圣诞开场动画的**播放进程**（由 `xmas.launch` 用同一个 Python 起；也可以直接跑它来看效果）。

    ClassLive.app/Contents/MacOS/python xmas/player.py          # 直接播一遍，不看日期、不写标记

窗口：盖住主屏幕的无边框 NSPanel（不激活 app、不进程序坞、不抢焦点）
  ① 底层 NSVisualEffectView —— 系统原生毛玻璃，虚化后面的桌面（深色外观）
  ② 中层 WKWebView —— 透明背景，载 `page/index.html?app=1`（树、雪、光斑、深蓝调色那层）
  ③ 顶层透明视图 —— 点任意处 = 跳到退场；Esc 同样
毛玻璃的淡入淡出跟着网页走：网页发 start / fadeout / end（messageHandler「cl」）。
系统开了「减少动态效果」→ 只显示一帧静止的树，淡入、停 3 s、淡出。

⚠️ WebKit 不走 pyobjc-framework-WebKit（requirements 里没有它，没装 uv 的机器补不了新依赖）：
   直接加载系统的 WebKit.framework，再用 `objc.lookUpClass` 取类。
⚠️ ObjC 子类定义在这里而不是 `objc_own.py`：这是独立进程，类名不会和主进程撞。
"""
from __future__ import annotations

import pathlib
import sys
import time

import objc
from AppKit import (NSAnimationContext, NSAppearance, NSApplication,
                    NSApplicationActivationPolicyAccessory, NSBackingStoreBuffered,
                    NSColor, NSPanel, NSScreen, NSStatusWindowLevel, NSView,
                    NSViewHeightSizable, NSViewWidthSizable, NSVisualEffectView,
                    NSWindowCollectionBehaviorCanJoinAllSpaces,
                    NSWindowCollectionBehaviorFullScreenAuxiliary,
                    NSWindowCollectionBehaviorStationary, NSWindowStyleMaskBorderless,
                    NSWindowStyleMaskNonactivatingPanel, NSWorkspace)
from Foundation import NSURL, NSBundle, NSObject, NSTimer

PAGE = pathlib.Path(__file__).resolve().parent / "page"
WATCHDOG_S = 20.0              # 无论如何 20 s 后退出（正常 11.6 s 播完）
FADE_IN_S, FADE_OUT_S = 0.9, 1.2   # 和网页 screenA 的淡入 / 淡出同长（index.html render 里）
STILL_HOLD_S = 3.0             # 减少动态效果：静止画面停多久

NSBundle.bundleWithPath_("/System/Library/Frameworks/WebKit.framework").load()
WKWebView = objc.lookUpClass("WKWebView")
WKWebViewConfiguration = objc.lookUpClass("WKWebViewConfiguration")

S: dict = {}


def _fade(view, to: float, secs: float) -> None:
    NSAnimationContext.beginGrouping()
    NSAnimationContext.currentContext().setDuration_(secs)
    view.animator().setAlphaValue_(to)
    NSAnimationContext.endGrouping()


def _quit() -> None:
    NSApplication.sharedApplication().terminate_(None)


def _after(secs: float, fn) -> None:
    S.setdefault("timers", []).append(
        NSTimer.scheduledTimerWithTimeInterval_repeats_block_(secs, False, lambda _t: fn()))


def _skip() -> None:
    web = S.get("web")
    if web is not None and not S.get("still"):
        web.evaluateJavaScript_completionHandler_("window.clSkip && clSkip()", None)


class XmasPanel(NSPanel):
    def canBecomeKeyWindow(self):           # 无边框面板默认当不了 key，就收不到 Esc
        return True

    def keyDown_(self, ev):
        if ev.keyCode() == 53:              # Esc
            _skip()

    def cancelOperation_(self, sender):
        _skip()


class XmasCatcher(NSView):
    def acceptsFirstMouse_(self, ev):       # 不激活 app 也能接第一下点击
        return True

    def mouseDown_(self, ev):
        _skip()


class XmasBridge(NSObject):
    # ⚠️ 不声明 protocols=[WKScriptMessageHandler]：这个协议在运行时里查不到（只加载了框架、没有类采用它），
    #    WebKit 只管调这个方法，签名手写成 void(id, id)
    @objc.typedSelector(b"v@:@@")
    def userContentController_didReceiveScriptMessage_(self, ucc, msg):
        m = str(msg.body())
        fx = S["fx"]
        print(f"{time.time():.2f} {m}", file=sys.stderr)   # 进 xmas.log：哪一步卡住了一眼看出
        if m == "start":
            _fade(fx, 1.0, FADE_IN_S)
        elif m == "fadeout":
            _fade(fx, 0.0, FADE_OUT_S)
        elif m == "end" and not S.get("ending"):
            S["ending"] = True
            _after(0.1, _quit)


def main() -> None:
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)    # 不进程序坞
    still = bool(NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion())
    S["still"] = still

    frame = NSScreen.mainScreen().frame()
    win = XmasPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        frame, NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
        NSBackingStoreBuffered, False)
    win.setLevel_(NSStatusWindowLevel)                   # 盖过普通窗口和自家开课面板
    win.setOpaque_(False)
    win.setBackgroundColor_(NSColor.clearColor())
    win.setHasShadow_(False)
    win.setReleasedWhenClosed_(False)
    win.setHidesOnDeactivate_(False)
    win.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                               | NSWindowCollectionBehaviorFullScreenAuxiliary
                               | NSWindowCollectionBehaviorStationary)

    bounds = ((0, 0), (frame.size.width, frame.size.height))
    root = NSView.alloc().initWithFrame_(bounds)
    fx = NSVisualEffectView.alloc().initWithFrame_(bounds)
    fx.setBlendingMode_(0)                               # behindWindow：虚化窗口后面的桌面
    fx.setMaterial_(15)                                  # fullScreenUI
    fx.setState_(1)                                      # active：app 不在前台也保持虚化
    fx.setAppearance_(NSAppearance.appearanceNamed_("NSAppearanceNameDarkAqua"))
    fx.setAlphaValue_(1.0 if still else 0.0)
    fx.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
    root.addSubview_(fx)

    cfg = WKWebViewConfiguration.alloc().init()
    bridge = XmasBridge.alloc().init()
    cfg.userContentController().addScriptMessageHandler_name_(bridge, "cl")
    web = WKWebView.alloc().initWithFrame_configuration_(bounds, cfg)
    web.setValue_forKey_(False, "drawsBackground")       # 网页透明，透出底下的毛玻璃
    web.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
    root.addSubview_(web)

    catcher = XmasCatcher.alloc().initWithFrame_(bounds)
    catcher.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
    root.addSubview_(catcher)

    win.setContentView_(root)
    S.update(win=win, fx=fx, web=web, bridge=bridge)

    url = (PAGE / "index.html").as_uri() + ("?app=1&t=8.0" if still else "?app=1")
    web.loadFileURL_allowingReadAccessToURL_(NSURL.URLWithString_(url),
                                             NSURL.fileURLWithPath_(str(PAGE)))
    if still:                                             # 静止画面：整窗淡入、停、淡出
        win.setAlphaValue_(0.0)
        _after(0.3, lambda: _fade(win, 1.0, 0.4))
        _after(0.7 + STILL_HOLD_S, lambda: _fade(win, 0.0, 0.6))
        _after(1.5 + STILL_HOLD_S, _quit)

    win.orderFrontRegardless()
    win.makeKeyWindow()
    _after(WATCHDOG_S, _quit)
    app.run()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:                                # noqa: BLE001
        print(f"xmas player 起不来：{e!r}", file=sys.stderr)
        sys.exit(1)
