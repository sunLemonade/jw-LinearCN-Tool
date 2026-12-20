"""LinearCN Tool — 入口（GUI + 命令行）。

用法：
  双击运行            打开图形界面
  --status [--report f]        输出客户端与汉化状态（JSON）
  --apply [--launch] [--report f]   一键汉化
  --restore [--launch] [--report f] 一键恢复英文
  --verify [--report f]        校验 asar 与 exe 完整性是否自洽
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import core


# ---------------------------------------------------------------------------
# 命令行模式（便于自动化测试与排障）
# ---------------------------------------------------------------------------

def _write_report(report: Optional[str], payload: Dict[str, Any]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    try:
        if report:
            Path(report).write_text(text, encoding="utf-8")
        if sys.stdout is not None:
            try:
                sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
            print(text)
    except Exception:
        pass


def run_cli(argv: list) -> int:
    try:
        if sys.stdout is not None:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if sys.stderr is not None:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    def make_logger(logs_list):
        def _log(m):
            logs_list.append(m)
            try:
                if sys.stdout is not None:
                    print(m)
            except Exception:
                pass
        return _log

    report = None
    if "--report" in argv:
        i = argv.index("--report")
        if i + 1 < len(argv):
            report = argv[i + 1]
    install_dir = None
    if "--install-dir" in argv:
        i = argv.index("--install-dir")
        if i + 1 < len(argv):
            install_dir = argv[i + 1]
    launch = "--launch" in argv

    if "--status" in argv:
        payload = core.get_status(install_dir)
        _write_report(report, payload)
        return 0
    if "--verify" in argv:
        payload = core.verify_installation(install_dir)
        _write_report(report, payload)
        return 0 if payload.get("ok") else 1
    if "--apply" in argv:
        logs = []
        res = core.apply_patch(install_dir, log=make_logger(logs))
        res["logs"] = logs
        if res.get("ok") and launch:
            d = core.find_linear_dir(install_dir)
            if d:
                core.launch_linear(d)
                res["launched"] = True
        _write_report(report, res)
        return 0 if res.get("ok") else 1
    if "--restore" in argv:
        logs = []
        res = core.restore_english(install_dir, log=make_logger(logs))
        res["logs"] = logs
        if res.get("ok") and launch:
            d = core.find_linear_dir(install_dir)
            if d:
                core.launch_linear(d)
                res["launched"] = True
        _write_report(report, res)
        return 0 if res.get("ok") else 1
    return 2


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------

def _enable_dpi_awareness() -> None:
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _detect_scale() -> float:
    """返回系统 DPI 缩放系数（96 DPI = 1.0）。"""
    try:
        import ctypes
        try:
            dpi = int(ctypes.windll.shcore.GetDpiForSystem())
        except Exception:
            dpi = int(ctypes.windll.user32.GetDpiForSystem())
        if dpi > 0:
            return max(1.0, round(dpi / 96.0, 2))
    except Exception:
        pass
    return 1.0


class App:
    BG = "#F4F5F7"
    CARD = "#FFFFFF"
    INK = "#16181D"
    SUB = "#6A6F78"
    ACCENT = "#5E6AD2"
    ACCENT_HOVER = "#4E5AC4"
    GREEN_FG = "#137A43"
    GREEN_BG = "#E3F5EA"
    ORANGE_FG = "#A85B00"
    ORANGE_BG = "#FFF0DC"
    RED_FG = "#B42318"
    RED_BG = "#FDECEA"
    GRAY_FG = "#565B63"
    GRAY_BG = "#EEF0F3"

    def __init__(self) -> None:
        import tkinter as tk
        from tkinter import ttk, messagebox, filedialog

        self.tk = tk
        self.ttk = ttk
        self.messagebox = messagebox
        self.root = tk.Tk()
        self.scale = _detect_scale()
        try:
            self.root.tk.call("tk", "scaling", 96.0 * self.scale / 72.0)
        except Exception:
            pass
        self.root.title("Linear 汉化工具")
        self.root.configure(bg=self.BG)
        self.root.geometry(f"{self.S(800)}x{self.S(700)}")
        self.root.minsize(self.S(800), self.S(700))
        self.root.resizable(False, False)
        ico = core.resource_path("assets/icon.ico")
        if ico.is_file():
            try:
                self.root.iconbitmap(default=str(ico))
            except Exception:
                pass

        self.family = "Microsoft YaHei UI"
        self.q: "queue.Queue[tuple]" = queue.Queue()
        self.busy = False
        self.status: Dict[str, Any] = {}

        self._build_styles()
        self._build_ui()
        self.root.after(80, self._poll_queue)
        self.root.bind("<FocusIn>", self._on_focus)
        self.refresh_status()
        self._log("工具已就绪，词条库与运行时脚本内置。")

    # ---------- helpers ----------
    def S(self, v: float) -> int:
        return int(round(v * getattr(self, "scale", 1.0)))

    # ---------- styles ----------
    def _build_styles(self) -> None:
        st = self.ttk.Style(self.root)
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure("Accent.TButton", font=(self.family, 11, "bold"), background=self.ACCENT,
                     foreground="#FFFFFF", borderwidth=0, focuscolor=self.ACCENT,
                     padding=(self.S(28), self.S(13)))
        st.map("Accent.TButton",
               background=[("disabled", "#B9BEDF"), ("pressed", "#414DB0"), ("active", self.ACCENT_HOVER)],
               foreground=[("disabled", "#F2F3FF")])
        st.configure("Ghost.TButton", font=(self.family, 10), background=self.CARD, foreground=self.INK,
                     borderwidth=1, relief="solid", padding=(self.S(20), self.S(11)), focuscolor=self.CARD)
        st.map("Ghost.TButton", background=[("disabled", "#F1F2F4"), ("active", "#F3F4F8"), ("pressed", "#E8EAF2")],
               foreground=[("disabled", "#A2A6AE")])
        st.configure("Link.TButton", font=(self.family, 9), background=self.CARD, foreground=self.ACCENT,
                     borderwidth=0, padding=(self.S(8), self.S(6)), focuscolor=self.CARD)
        st.map("Link.TButton", background=[("active", "#F1F2FA")], foreground=[("disabled", "#A2A6AE")])
        st.configure("Card.TFrame", background=self.CARD)
        st.configure("TCheckbutton", background=self.CARD, foreground=self.SUB, font=(self.family, 9))
        st.map("TCheckbutton", background=[("active", self.CARD)])
        st.configure("Thin.Horizontal.TProgressbar", troughcolor="#E9EBEF", background=self.ACCENT,
                     bordercolor="#E9EBEF", lightcolor=self.ACCENT, darkcolor=self.ACCENT, thickness=self.S(5))

    # ---------- ui ----------
    def _card(self, parent) -> "Any":
        tk = self.tk
        outer = tk.Frame(parent, bg="#E4E6EB", highlightthickness=0)
        inner = tk.Frame(outer, bg=self.CARD)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        return outer, inner

    def _build_ui(self) -> None:
        tk = self.tk
        S = self.S
        # Header
        header = tk.Frame(self.root, bg="#17181D", height=S(108))
        header.pack(fill="x")
        header.pack_propagate(False)
        left = tk.Frame(header, bg="#17181D")
        left.pack(side="left", padx=S(30), pady=S(20))
        tk.Label(left, text="Linear 汉化工具", bg="#17181D", fg="#FFFFFF",
                 font=(self.family, 20, "bold")).pack(anchor="w")
        tk.Label(left, text="LinearCN Desktop · Windows 便携版 · 动态界面汉化", bg="#17181D", fg="#9DA3B0",
                 font=(self.family, 9)).pack(anchor="w", pady=(S(5), 0))
        badge = tk.Frame(header, bg="#2A2C36")
        badge.pack(side="right", padx=S(30))
        tk.Label(badge, text=f"v{core.TOOL_VERSION}", bg="#2A2C36", fg="#C9CDE8",
                 font=(self.family, 9, "bold"), padx=S(12), pady=S(5)).pack()

        body = tk.Frame(self.root, bg=self.BG)
        body.pack(fill="both", expand=True, padx=S(24), pady=(S(16), S(10)))

        # Status card
        outer, card = self._card(body)
        outer.pack(fill="x")
        top = tk.Frame(card, bg=self.CARD)
        top.pack(fill="x", padx=S(20), pady=(S(15), S(7)))
        tk.Label(top, text="客户端状态", bg=self.CARD, fg=self.INK,
                 font=(self.family, 11, "bold")).pack(side="left")
        self.pill = tk.Label(top, text="检测中…", bg=self.GRAY_BG, fg=self.GRAY_FG,
                             font=(self.family, 9, "bold"), padx=S(12), pady=S(4))
        self.pill.pack(side="right")

        grid = tk.Frame(card, bg=self.CARD)
        grid.pack(fill="x", padx=S(20), pady=(S(2), S(14)))
        grid.grid_columnconfigure(1, weight=1)
        self.vals: Dict[str, Any] = {}
        rows = [("install", "安装位置"), ("version", "客户端版本"), ("entries", "词条数量"), ("backup", "原始备份")]
        for r, (key, label) in enumerate(rows):
            tk.Label(grid, text=label, bg=self.CARD, fg=self.SUB, font=(self.family, 9),
                     anchor="w", width=9).grid(row=r, column=0, sticky="w", pady=S(3))
            val = tk.Label(grid, text="—", bg=self.CARD, fg=self.INK, font=(self.family, 9),
                           anchor="w", justify="left", wraplength=S(590))
            val.grid(row=r, column=1, sticky="w", pady=S(3))
            self.vals[key] = val

        # Banner (update / not installed)
        self.banner_outer = tk.Frame(body, bg=self.ORANGE_BG)
        self.banner = tk.Label(self.banner_outer, text="", bg=self.ORANGE_BG, fg=self.ORANGE_FG,
                               font=(self.family, 9, "bold"), anchor="w", justify="left",
                               wraplength=S(700), padx=S(16), pady=S(10))
        self.banner.pack(fill="x")

        # Actions card
        outer2, card2 = self._card(body)
        self.actions_outer = outer2
        outer2.pack(fill="x", pady=(S(14), 0))
        act = tk.Frame(card2, bg=self.CARD)
        act.pack(fill="x", padx=S(20), pady=(S(16), 0))
        self.btn_apply = self.ttk.Button(act, text="一键汉化", style="Accent.TButton", command=self.on_apply)
        self.btn_apply.pack(side="left")
        self.btn_restore = self.ttk.Button(act, text="恢复英文", style="Ghost.TButton", command=self.on_restore)
        self.btn_restore.pack(side="left", padx=(S(10), 0))
        self.btn_refresh = self.ttk.Button(act, text="刷新检测", style="Ghost.TButton", command=self.refresh_status)
        self.btn_refresh.pack(side="left", padx=(S(10), 0))
        self.btn_folder = self.ttk.Button(act, text="打开备份文件夹", style="Link.TButton", command=self.open_backup_dir)
        self.btn_folder.pack(side="right")
        self.var_launch = tk.BooleanVar(value=True)
        chk = self.ttk.Checkbutton(card2, text="操作完成后自动启动 Linear", variable=self.var_launch)
        chk.pack(anchor="w", padx=S(20), pady=(S(4), S(14)))

        # Log card
        log_outer = tk.Frame(body, bg="#0F1116")
        log_outer.pack(fill="both", expand=True, pady=(S(14), 0))
        log_head = tk.Frame(log_outer, bg="#0F1116")
        log_head.pack(fill="x", padx=S(16), pady=(S(10), 0))
        tk.Label(log_head, text="执行日志", bg="#0F1116", fg="#8E96A8",
                 font=(self.family, 9, "bold")).pack(side="left")
        self.progress = self.ttk.Progressbar(log_head, style="Thin.Horizontal.TProgressbar",
                                             mode="indeterminate", length=S(160))
        # 仅在任务进行中显示进度条
        self.log_text = tk.Text(log_outer, bg="#0F1116", fg="#D5DAE3", insertbackground="#D5DAE3",
                                relief="flat", borderwidth=0, highlightthickness=0,
                                font=("Consolas", 9), height=9, wrap="word", padx=S(16), pady=S(8),
                                state="disabled")
        self.log_text.pack(fill="both", expand=True, padx=S(4), pady=(S(2), S(8)))

        # Footer
        foot = tk.Label(self.root, bg=self.BG, fg="#8B9099", font=(self.family, 8),
                        text="仅修改 Linear 安装目录内的 app.asar 与完整性元数据 · 不读写用户数据 · 不拦截网络请求 · 不关闭安全 Fuse")
        foot.pack(side="bottom", pady=(0, S(10)))

    # ---------- logging ----------
    def _append_log(self, line: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        if self.log_text.index("end-1c") != "1.0":
            self.log_text.insert("end", "\n")
        self.log_text.insert("end", f"[{ts}] {line}")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _log(self, line: str) -> None:
        self.q.put(("log", line))

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._append_log(payload)
                elif kind == "done":
                    task, result = payload
                    self._finish_task(task, result)
        except queue.Empty:
            pass
        self.root.after(80, self._poll_queue)

    # ---------- status ----------
    def _set_pill(self, text: str, fg: str, bg: str) -> None:
        self.pill.configure(text=text, fg=fg, bg=bg)

    def refresh_status(self) -> None:
        if self.busy:
            return
        try:
            st = core.get_status()
        except Exception as e:
            st = {"installed": False, "message": f"检测失败：{e}", "entries": len(core.load_dictionaries()[0]),
                  "version": "", "install_dir": "", "backup": None, "needs_reapply": False, "patched": False}
        self.status = st
        if not st.get("installed"):
            self.vals["install"].configure(text="未检测到（请确认已安装 Linear 桌面客户端）", fg=self.RED_FG)
            self.vals["version"].configure(text="—", fg=self.SUB)
            self._set_pill("未安装", self.RED_FG, self.RED_BG)
            self._show_banner("未检测到 Linear 客户端。请先安装 Linear Windows 版（默认位于 %LOCALAPPDATA%\\Programs\\Linear）。", "error")
            self.btn_apply.configure(state="disabled")
            self.btn_restore.configure(state="disabled")
        else:
            self.vals["install"].configure(text=st["install_dir"], fg=self.INK)
            v = st.get("version") or st.get("exe_version") or "未知"
            self.vals["version"].configure(text=f"{v}（Linear 桌面客户端）", fg=self.INK)
            self.vals["entries"].configure(text=f"{st.get('entries', 0)} 条英文界面词条 + 动态匹配规则", fg=self.INK)
            bk = st.get("backup")
            if bk and bk.get("dir"):
                self.vals["backup"].configure(text=f"{bk['dir']}（{bk.get('created_at', '')[:19].replace('T', ' ')}）", fg=self.INK)
            else:
                self.vals["backup"].configure(text="尚无备份（首次汉化时会自动创建）", fg=self.SUB)
            if st.get("patched"):
                self._set_pill("已汉化", self.GREEN_FG, self.GREEN_BG)
                self._show_banner("", "none")
                self.btn_apply.configure(text="重新应用汉化")
                self.btn_restore.configure(state="normal")
            elif st.get("needs_reapply"):
                self._set_pill("汉化失效", self.ORANGE_FG, self.ORANGE_BG)
                self._show_banner(st.get("message", "汉化已失效，请重新应用"), "warn")
                self.btn_apply.configure(text="重新应用汉化")
                self.btn_restore.configure(state="normal" if bk else "disabled")
            else:
                self._set_pill("未汉化", self.GRAY_FG, self.GRAY_BG)
                self._show_banner("", "none")
                self.btn_apply.configure(text="一键汉化")
                self.btn_restore.configure(state="normal" if bk else "disabled")
        self.btn_apply.configure(state="normal" if st.get("installed") else "disabled")

    def _show_banner(self, text: str, level: str) -> None:
        if not text or level == "none":
            self.banner_outer.pack_forget()
            return
        if level == "warn":
            fg, bg = self.ORANGE_FG, self.ORANGE_BG
        elif level == "info":
            fg, bg = "#2B4C9B", "#E8EEFF"
        else:
            fg, bg = self.RED_FG, self.RED_BG
        self.banner_outer.configure(bg=bg)
        self.banner.configure(text=text, fg=fg, bg=bg)
        self.banner_outer.pack(fill="x", pady=(10, 0), before=self.actions_outer)

    # ---------- tasks ----------
    def _on_focus(self, _evt=None) -> None:
        pass

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.btn_apply.configure(state=state)
        self.btn_restore.configure(state=state)
        self.btn_refresh.configure(state=state)
        if busy:
            try:
                self.progress.pack(side="right", pady=self.S(4))
                self.progress.configure(mode="indeterminate")
                self.progress.start(12)
            except Exception:
                pass
        else:
            try:
                self.progress.stop()
                self.progress.pack_forget()
            except Exception:
                pass

    def on_apply(self) -> None:
        if self.busy:
            return
        st = self.status
        if not st.get("installed"):
            self.messagebox.showwarning("未检测到 Linear", "请先安装 Linear 桌面客户端。")
            return
        if core.is_linear_running():
            ok = self.messagebox.askokcancel("关闭 Linear", "汉化前需要关闭正在运行的 Linear，完成后会自动重新启动。\n是否继续？")
            if not ok:
                return
        self._set_busy(True)
        self._log("开始一键汉化…")
        self._run_worker("apply", lambda: core.apply_patch(log=self._log))

    def on_restore(self) -> None:
        if self.busy:
            return
        if not self.messagebox.askyesno("恢复英文", "将使用原始备份覆盖 app.asar 与 Linear.exe，恢复为英文原版。\n是否继续？"):
            return
        self._set_busy(True)
        self._log("开始恢复英文…")
        self._run_worker("restore", lambda: core.restore_english(log=self._log))

    def _run_worker(self, task: str, fn: Callable[[], Dict[str, Any]]) -> None:
        def runner() -> None:
            try:
                res = fn()
            except Exception as e:
                traceback.print_exc()
                res = {"ok": False, "message": f"发生未预期错误：{e}"}
            self.q.put(("done", (task, res)))
        threading.Thread(target=runner, daemon=True).start()

    def _finish_task(self, task: str, res: Dict[str, Any]) -> None:
        self._set_busy(False)
        if res.get("ok"):
            self._log(res.get("message", "完成") + " ✓")
            self.refresh_status()
            launch = bool(self.var_launch.get())
            if launch and not core.is_linear_running():
                d = core.find_linear_dir()
                if d:
                    try:
                        core.launch_linear(d)
                        self._log("已启动 Linear。")
                    except Exception as e:
                        self._log(f"启动 Linear 失败：{e}")
            self.messagebox.showinfo("Linear 汉化工具", res.get("message", "操作完成"))
        else:
            self._log(f'失败：{res.get("message", "未知错误")}')
            self.refresh_status()
            self.messagebox.showerror("Linear 汉化工具", res.get("message", "操作失败"))

    def open_backup_dir(self) -> None:
        d = core.backups_dir()
        try:
            os.startfile(str(d))  # type: ignore[attr-defined]
        except Exception as e:
            self.messagebox.showwarning("打开失败", str(e))

    def run(self) -> None:
        self.root.mainloop()


def main() -> int:
    argv = sys.argv[1:]
    if any(a in argv for a in ("--status", "--apply", "--restore", "--verify")):
        return run_cli(argv)
    _enable_dpi_awareness()
    app = App()
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
