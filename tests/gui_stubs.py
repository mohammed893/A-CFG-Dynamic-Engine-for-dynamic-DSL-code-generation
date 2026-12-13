"""
Minimal fake customtkinter/tkinter, used only by test_gui_constructors.py.

This environment has no system tkinter installed, so the real
customtkinter (and tkinter itself) can't be imported here at all. These
stubs model just enough of their surface - attribute access, method
calls, widget construction - to let GUI classes under app/gui/ actually
run their __init__ methods, so a real test run catches the kind of
mistake static analysis misses (a wrong base class, a broken import, a
dropped parameter, a hook method that stops firing) instead of only
checking that the files parse.

install_gui_stubs() only replaces customtkinter/tkinter in sys.modules
when the real packages aren't importable, so on a machine that does have
a real display and a real customtkinter installed, these tests exercise
the genuine library instead of the stub.
"""

import sys
import types


class _Mock:
    """Accepts any constructor args/kwargs and any attribute access or
    call, returning another _Mock - enough to let widget-building code
    run without raising, without pretending to actually render anything."""

    def __init__(self, *args, **kwargs):
        pass

    def __getattr__(self, name):
        return _Mock()

    def __call__(self, *args, **kwargs):
        return _Mock()

    def __getitem__(self, item):
        return _Mock()


def _build_fake_customtkinter():
    mod = types.ModuleType("customtkinter")

    class CTkFrame(_Mock):
        def __init__(self, master=None, **kwargs):
            self.master = master

    mod.CTkFrame = CTkFrame
    for name in (
        "CTkLabel",
        "CTkButton",
        "CTkTextbox",
        "CTkToplevel",
        "CTkScrollableFrame",
        "CTkEntry",
        "CTkComboBox",
        "CTkOptionMenu",
        "CTkSegmentedButton",
        "CTkSlider",
        "CTkSwitch",
        "CTkTabview",
        "CTkFont",
    ):
        setattr(mod, name, _Mock)

    mod.set_appearance_mode = lambda *a, **kw: None
    mod.set_default_color_theme = lambda *a, **kw: None
    mod.get_appearance_mode = lambda *a, **kw: "Dark"
    return mod


def _build_fake_tkinter():
    mod = types.ModuleType("tkinter")

    class Menu(_Mock):
        pass

    class BooleanVar:
        def __init__(self, value=False, **kwargs):
            self._value = value

        def get(self):
            return self._value

        def set(self, value):
            self._value = value

    class StringVar:
        def __init__(self, value="", **kwargs):
            self._value = value

        def get(self):
            return self._value

        def set(self, value):
            self._value = value

    mod.Menu = Menu
    mod.BooleanVar = BooleanVar
    mod.StringVar = StringVar

    def _module_getattr(name):
        return _Mock

    mod.__getattr__ = _module_getattr
    return mod


def install_gui_stubs():
    """Install fake customtkinter/tkinter modules in sys.modules, but only
    for whichever of the two aren't genuinely importable here.

    Returns True if tkinter itself had to be stubbed (no real tkinter on
    this machine), False if the real tkinter is in use. Callers that need
    a "master" widget to construct a frame with should check this: a bare
    `object()` satisfies the stub (which accepts anything), but the real
    customtkinter/tkinter constructors require an actual Tk widget with a
    working `.tk` interpreter handle, or they fail with something like
    `AttributeError: 'object' object has no attribute 'tk'`.
    """
    try:
        import customtkinter  # noqa: F401
    except ImportError:
        sys.modules["customtkinter"] = _build_fake_customtkinter()

    try:
        import tkinter  # noqa: F401
    except ImportError:
        sys.modules["tkinter"] = _build_fake_tkinter()
        return True
    return False
