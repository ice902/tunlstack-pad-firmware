"""The flasher's window: one small window that shows the controller's steps.

    python -m tunlpadflash          (no arguments) opens it

Two halves:

* ``Screen`` turns each ``controller.Step`` into a ``View`` (title, text,
  picture, progress bar, buttons). Pure: no tkinter, so the tests check every
  mapping without opening a window.
* ``Window`` draws a ``View`` with tkinter and turns button clicks into calls on
  the controller. The controller runs in a worker thread; steps come back over a
  queue and are drawn on the window's own thread.

No flashing decisions live here. What to do next, what is safe, and what every
message says all come from ``controller``.
"""
from __future__ import annotations

import ctypes
import queue
import threading
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import __version__, bundle, supportlog
from . import controller as C

APP_TITLE = "TUNLstack Pad Flasher"

#: Button words for the controller's actions.
ACTION_LABEL = {C.FLASH: "Flash", C.UPDATE: "Update", C.RESTORE: "Restore original",
                C.FINISH: "Finish"}

# Button commands the window carries out.
RUN = "run"            # start a flow: Button.action on Button.pad
RETRY = "retry"        # run the failed flow again from where it makes sense
LOOK = "look"          # look for pads again (the first screen)
START = "start"        # yes, write (the confirm step)
CANCEL = "cancel"      # no, don't write (the confirm step)
CLOSE = "close"


@dataclass(frozen=True)
class Button:
    label: str
    command: str
    action: Optional[str] = None
    pad: Optional[str] = None
    primary: bool = False


@dataclass(frozen=True)
class View:
    step_id: str
    title: str
    body: str
    status: str = ""                       # a small line under the text
    image: Optional[str] = None            # picture name, e.g. "kb16-hold"
    progress: Optional[float] = None       # None: no bar
    indeterminate: bool = False            # a moving bar: busy, amount unknown
    buttons: Tuple[Button, ...] = ()
    detail: str = ""                       # technical detail, behind "Details"
    guard_close: bool = False              # closing now would interrupt a write
    final: bool = False                    # the flow finished and worked


LOOKING = View("looking", "Looking for your pad", "Make sure your pad is plugged in.")


class Screen:
    """Step -> View. Remembers just enough to keep an instruction on screen
    while the controller waits for the person to follow it."""

    def __init__(self) -> None:
        self._last: Optional[View] = None

    def reset(self) -> None:
        self._last = None

    def show(self, step: C.Step, running: bool) -> View:
        """``running``: the step comes from a flow (Flash, Update, Restore,
        Finish), not from the first screen's look at what is plugged in."""
        view = self._view(step, running)
        self._last = view
        return view

    def _view(self, step: C.Step, running: bool) -> View:
        last = self._last
        if step.outcome is not None:
            return self._finished(step)
        if not running:
            return self._first_screen(step)
        if step.id == "confirm":
            return View(step.id, step.title, step.body, detail=step.detail,
                        buttons=(Button("Start", START, primary=True),
                                 Button("Cancel", CANCEL)))
        if step.id == "write":
            writing = (step.progress or 0.0) < 1.0
            if last is not None and last.step_id == "write":
                body, status = last.body, ("" if step.body == last.body else step.body)
            else:
                body, status = step.body, ""
            return View(step.id, step.title, body, status=status, progress=step.progress or 0.0,
                        indeterminate=writing, guard_close=writing)
        if step.id == "wait_bootloader" and last is not None \
                and last.step_id in ("instruct_key_hold", "wait_bootloader") and last.image:
            # Keep the picture and the steps up while waiting for the person.
            return View(step.id, last.title, last.body, status=step.body, image=last.image)
        return View(step.id, step.title, step.body, image=step.image)

    @staticmethod
    def _finished(step: C.Step) -> View:
        if step.outcome == C.DONE:
            buttons = (Button("Close", CLOSE, primary=True), Button("Start over", LOOK))
            return View(step.id, step.title, step.body, buttons=buttons, detail=step.detail,
                        final=True)
        if step.can_retry:
            buttons = (Button("Retry", RETRY, primary=True), Button("Close", CLOSE))
        else:
            buttons = (Button("Start over", LOOK, primary=True), Button("Close", CLOSE))
        return View(step.id, step.title, step.body, buttons=buttons, detail=step.detail)

    @staticmethod
    def _first_screen(step: C.Step) -> View:
        pads = {pad for _action, pad in step.actions}
        buttons: List[Button] = []
        for action, pad in step.actions:
            label = ACTION_LABEL.get(action, action.title())
            if len(pads) > 1:
                label = "%s (%s)" % (label, C.NAME.get(pad, pad))
            buttons.append(Button(label, RUN, action=action, pad=pad, primary=not buttons))
        if step.can_retry:
            buttons.append(Button("Retry", LOOK, primary=not buttons))
        return View(step.id, step.title, step.body, image=step.image, buttons=tuple(buttons),
                    detail=step.detail)


def pick_image(name: str, scale: float, available: Callable[[str], bool]) -> Optional[str]:
    """The picture file for a screen scale: the drawn size nearest to it (ties
    go to the bigger one), among the files that exist."""
    choices = [(1.0, "%s.png" % name), (1.5, "%s@1.5x.png" % name), (2.0, "%s@2x.png" % name)]
    choices = [c for c in choices if available(c[1])]
    if not choices:
        return None
    return min(choices, key=lambda c: (abs(c[0] - scale), -c[0]))[1]


# -- the window ------------------------------------------------------------------

BG = "#0F1722"
TEXT = "#E6EDF5"
MUTED = "#94A3B8"
ICE = "#38BDF8"
ICE_HOVER = "#7DD3FC"
ON_ICE = "#0B1220"
SECONDARY = "#1E293B"
SECONDARY_HOVER = "#2B3A52"
TROUGH = "#1E293B"
DETAIL_BG = "#162131"

WIDTH, MIN_HEIGHT = 560, 420
PAD = 24
FONT = "Segoe UI"


_GA_ROOT = 2


def _root_ancestor(hwnd: int) -> Optional[int]:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetAncestor.restype = ctypes.c_void_p
    user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    return user32.GetAncestor(hwnd, _GA_ROOT)


def window_handle(root: Any,
                  ancestor: Callable[[int], Optional[int]] = _root_ancestor) -> Optional[int]:
    """The handle of the top-level window Windows sees for ``root``. Tk draws
    the window's contents in a child window inside it (``winfo_id``)."""
    try:
        root.update_idletasks()
        inner = int(root.winfo_id())
    except Exception:  # noqa: BLE001 - no window, no owner
        return None
    try:
        return ancestor(inner) or inner
    except (OSError, AttributeError):
        return inner


def _dpi_aware() -> None:
    """Sharp text on scaled displays: tell Windows the window scales itself."""
    try:
        shcore = ctypes.WinDLL("shcore")
        shcore.SetProcessDpiAwareness.restype = ctypes.c_long
        shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
        shcore.SetProcessDpiAwareness(1)              # system DPI aware
        return
    except (OSError, AttributeError):
        pass
    try:
        user32 = ctypes.WinDLL("user32")
        user32.SetProcessDPIAware.restype = ctypes.c_int
        user32.SetProcessDPIAware()
    except (OSError, AttributeError):
        pass


class Window:
    def __init__(self, ports: Any = None) -> None:
        import tkinter as tk
        from tkinter import font as tkfont
        from tkinter import ttk

        self.tk = tk
        self.ttk = ttk
        _dpi_aware()
        self.root = root = tk.Tk()
        root.withdraw()
        root.title(APP_TITLE)
        root.configure(bg=BG)
        root.resizable(False, False)
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
        self.fonts = {
            "app": tkfont.Font(root, family=FONT, size=-self.px(12)),
            "title": tkfont.Font(root, family=FONT, size=-self.px(22), weight="bold"),
            "body": tkfont.Font(root, family=FONT, size=-self.px(16)),
            "status": tkfont.Font(root, family=FONT, size=-self.px(14)),
            "button": tkfont.Font(root, family=FONT, size=-self.px(15), weight="bold"),
            "small": tkfont.Font(root, family=FONT, size=-self.px(12)),
        }
        style = ttk.Style(root)
        style.theme_use("clam")
        # The base progress-bar style: the bar below uses it (its default
        # orientation inherits these colours).
        style.configure("TProgressbar", troughcolor=TROUGH, background=ICE,
                        bordercolor=TROUGH, lightcolor=ICE, darkcolor=ICE,
                        thickness=self.px(8))
        self._icon()
        self._images: Dict[str, Any] = {}
        self._build()

        self.screen = Screen()
        self.events: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
        self.answer: "queue.Queue[bool]" = queue.Queue()
        self.view = LOOKING
        self.busy = False
        self._running = False
        self.ctl = C.Controller(ports or C.RealPorts(), on_step=self._on_step_worker,
                                confirm=self._confirm_worker)
        root.protocol("WM_DELETE_WINDOW", self._close_clicked)
        root.bind("<Return>", lambda _e: self._press_primary())
        self.render(LOOKING)
        self._center()
        root.deiconify()
        self._own_prompts()
        self._job(LOOK)
        root.after(50, self._pump)

    def _own_prompts(self) -> None:
        """Every administrator prompt belongs to this window, so Windows shows it
        in front rather than only flashing on the taskbar (the prompts are asked
        for from the worker thread). Read here, on the window's own thread."""
        if hasattr(self.ctl.ports, "owner_window"):
            self.ctl.ports.owner_window = window_handle(self.root)

    # -- sizes ---------------------------------------------------------------

    def px(self, n: float) -> int:
        return int(round(n * self.scale))

    def _icon(self) -> None:
        path = bundle.assets_dir() / "icon.png"
        try:
            self._icon_image = self.tk.PhotoImage(master=self.root, file=str(path))
            self.root.iconphoto(True, self._icon_image)
        except self.tk.TclError:
            pass

    def _image(self, name: str) -> Optional[Any]:
        folder = bundle.assets_dir()
        file = pick_image(name, self.scale, lambda f: (folder / f).is_file())
        if file is None:
            return None
        if file not in self._images:
            try:
                self._images[file] = self.tk.PhotoImage(master=self.root, file=str(folder / file))
            except self.tk.TclError:
                return None
        return self._images[file]

    # -- layout --------------------------------------------------------------

    def _build(self) -> None:
        tk, root, px = self.tk, self.root, self.px
        self.frame = tk.Frame(root, bg=BG, padx=px(PAD), pady=px(PAD - 4))
        self.frame.pack(fill="both", expand=True)
        self.app_label = tk.Label(self.frame, text="%s  %s" % (APP_TITLE, __version__),
                                  font=self.fonts["app"], fg=MUTED, bg=BG, anchor="w")
        self.app_label.pack(fill="x")
        self.title = tk.Label(self.frame, font=self.fonts["title"], fg=TEXT, bg=BG,
                              anchor="w", justify="left", wraplength=px(WIDTH - 2 * PAD))
        self.title.pack(fill="x", pady=(px(4), px(12)))
        self.middle = tk.Frame(self.frame, bg=BG)
        self.middle.pack(fill="x")
        self.body = tk.Label(self.middle, font=self.fonts["body"], fg=TEXT, bg=BG,
                             anchor="nw", justify="left")
        self.picture = tk.Label(self.middle, bg=BG, bd=0)
        self.status = tk.Label(self.frame, font=self.fonts["status"], fg=MUTED, bg=BG,
                               anchor="w", justify="left")
        self.bar = self.ttk.Progressbar(self.frame, maximum=1.0)
        self.detail_box = tk.Text(self.frame, font=self.fonts["small"], fg=MUTED, bg=DETAIL_BG,
                                  height=4, bd=0, highlightthickness=0, wrap="word",
                                  padx=px(8), pady=px(6))
        self.bottom = tk.Frame(self.frame, bg=BG)
        self.bottom.pack(fill="x", side="bottom", pady=(px(16), 0))
        self.details_link = tk.Label(self.bottom, text="Details", font=self.fonts["small"],
                                     fg=MUTED, bg=BG, cursor="hand2")
        self.details_link.bind("<Button-1>", lambda _e: self._toggle_detail())
        self.buttons_frame = tk.Frame(self.bottom, bg=BG)
        self.buttons_frame.pack(side="right", anchor="s")
        self._detail_open = False
        self._buttons: List[Tuple[Button, Any]] = []

    def _button(self, parent: Any, spec: Button) -> Any:
        tk, px = self.tk, self.px
        bg, fg, hover = (ICE, ON_ICE, ICE_HOVER) if spec.primary else \
            (SECONDARY, TEXT, SECONDARY_HOVER)
        b = tk.Button(parent, text=spec.label, font=self.fonts["button"], bg=bg,
                      fg=fg, activebackground=hover, activeforeground=fg, relief="flat", bd=0,
                      highlightthickness=0, padx=px(18), pady=px(7), cursor="hand2",
                      command=lambda: self._clicked(spec))
        b.bind("<Enter>", lambda _e: b.configure(bg=hover))
        b.bind("<Leave>", lambda _e: b.configure(bg=bg))
        return b

    def render(self, view: View) -> None:
        px = self.px
        self.view = view
        self.title.configure(text=view.title)
        image = self._image(view.image) if view.image else None
        self.body.pack_forget()
        self.picture.pack_forget()
        if image is not None:
            self.picture.configure(image=image)
            self.picture.pack(side="right", anchor="n", padx=(px(16), 0))
            self.body.configure(text=view.body, wraplength=px(WIDTH - 2 * PAD - 16) -
                                image.width())
        else:
            self.body.configure(text=view.body, wraplength=px(WIDTH - 2 * PAD))
        self.body.pack(side="left", fill="both", expand=True)

        for widget in (self.status, self.bar, self.detail_box):
            widget.pack_forget()
        if view.progress is not None:
            self.bar.pack(fill="x", pady=(px(12), 0), before=self.bottom)
            if view.indeterminate:
                self.bar.configure(mode="indeterminate")
                self.bar.start(15)
            else:
                self.bar.stop()
                self.bar.configure(mode="determinate", value=view.progress)
        else:
            self.bar.stop()
        if view.status:
            self.status.configure(text=view.status, wraplength=px(WIDTH - 2 * PAD))
            self.status.pack(fill="x", pady=(px(10), 0), before=self.bottom)

        self._detail_open = False
        self.details_link.pack_forget()
        if view.detail:
            self.details_link.configure(text="Details")
            self.details_link.pack(side="left", anchor="s")
        self._place_buttons(view.buttons, bool(view.detail))
        self._fit()

    def _place_buttons(self, specs: Tuple[Button, ...], beside_link: bool) -> None:
        """Right-aligned, in order, wrapping onto another row when they don't fit.
        (Enter presses the primary button; Tab still reaches every button.)"""
        px = self.px
        for child in self.buttons_frame.winfo_children():
            child.destroy()
        self._buttons = []
        room = px(WIDTH - 2 * PAD)
        if beside_link:
            room -= self.details_link.winfo_reqwidth() + px(16)
        row, used = None, 0
        for spec in specs:
            if row is None:
                row = self.tk.Frame(self.buttons_frame, bg=BG)
                row.pack(side="top", anchor="e")
            w = self._button(row, spec)
            need = w.winfo_reqwidth() + (px(10) if used else 0)
            if used and used + need > room:
                w.destroy()
                row = self.tk.Frame(self.buttons_frame, bg=BG)
                row.pack(side="top", anchor="e", pady=(px(8), 0))
                w = self._button(row, spec)
                used, need = 0, w.winfo_reqwidth()
            w.pack(side="left", padx=(px(10) if used else 0, 0))
            used += need
            self._buttons.append((spec, w))

    def _toggle_detail(self) -> None:
        self._detail_open = not self._detail_open
        if self._detail_open:
            self.detail_box.configure(state="normal")
            self.detail_box.delete("1.0", "end")
            self.detail_box.insert("1.0", self.view.detail)
            self.detail_box.configure(state="disabled")
            self.detail_box.pack(fill="x", pady=(self.px(10), 0), before=self.bottom)
            self.details_link.configure(text="Hide details")
        else:
            self.detail_box.pack_forget()
            self.details_link.configure(text="Details")
        self._fit()

    def _fit(self) -> None:
        self.root.update_idletasks()
        w = self.px(WIDTH)
        h = max(self.px(MIN_HEIGHT), self.frame.winfo_reqheight())
        self.root.geometry("%dx%d" % (w, h))

    def _center(self) -> None:
        self.root.update_idletasks()
        w, h = self.px(WIDTH), max(self.px(MIN_HEIGHT), self.frame.winfo_reqheight())
        x = max(0, (self.root.winfo_screenwidth() - w) // 2)
        y = max(0, (self.root.winfo_screenheight() - h) // 3)
        self.root.geometry("%dx%d+%d+%d" % (w, h, x, y))

    # -- clicks --------------------------------------------------------------

    def _press_primary(self) -> None:
        for spec, _w in self._buttons:
            if spec.primary:
                self._clicked(spec)
                return

    def _clicked(self, spec: Button) -> None:
        if spec.command == CLOSE:
            self._close_clicked()
        elif spec.command in (START, CANCEL):
            self.render(View("confirm", self.view.title, self.view.body))
            self.answer.put(spec.command == START)
        elif self.busy:
            # the worker is still wrapping up the step that drew this button
            self.root.after(100, lambda: self._clicked(spec))
        else:
            self._job(spec.command, spec.action, spec.pad)

    def _close_clicked(self) -> None:
        if self.view.guard_close:
            from tkinter import messagebox
            if not messagebox.askyesno(
                    APP_TITLE, "The firmware is being written right now. If you close the "
                               "flasher, your pad stays in flashing mode until you run it "
                               "again.\n\nClose anyway?", icon="warning", default="no",
                    parent=self.root):
                return
        self.answer.put(False)            # a pending confirm: don't write
        self.root.destroy()

    # -- the worker ----------------------------------------------------------

    def _job(self, command: str, action: Optional[str] = None, pad: Optional[str] = None) -> None:
        self.busy = True
        running = command != LOOK
        self._running = running
        self.screen.reset()
        if command == LOOK:
            self.render(LOOKING)
        while not self.answer.empty():
            self.answer.get_nowait()
        thread = threading.Thread(target=self._work, args=(command, action, pad),
                                  name="flasher", daemon=True)
        thread.start()

    def _work(self, command: str, action: Optional[str], pad: Optional[str]) -> None:
        try:
            if command == LOOK:
                self.ctl.startup()
            elif command == RETRY:
                if self.ctl.retry() is None:
                    self._running = False
                    self.ctl.startup()
            else:
                self.ctl.run(action, pad)
        except Exception as exc:  # noqa: BLE001 - an OS surprise outside a flow
            self.ctl.log("error", supportlog.describe(exc))
            self.events.put(("step", (C.Step(
                "error", "Something went wrong",
                "Unplug the pad, plug it back in, and click Retry.", can_retry=True,
                outcome=C.FAILED, detail=repr(exc)), False)))
        self.events.put(("idle", None))

    def _on_step_worker(self, step: C.Step) -> None:
        self.events.put(("step", (step, self._running)))

    def _confirm_worker(self, _step: C.Step) -> bool:
        return self.answer.get()

    def _pump(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "step":
                    step, running = payload
                    self.render(self.screen.show(step, running))
                elif kind == "idle":
                    self.busy = False
        except queue.Empty:
            pass
        try:
            self.root.after(50, self._pump)
        except self.tk.TclError:
            pass

    def mainloop(self) -> None:
        self.root.mainloop()


def main(ports: Any = None) -> int:
    Window(ports).mainloop()
    return 0
