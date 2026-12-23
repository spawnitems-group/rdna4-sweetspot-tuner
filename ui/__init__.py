"""Desktop client. Importing the package does not create a Tcl interpreter."""


def run(controller) -> None:
    import sys
    import tkinter as tk

    from .dashboard import Dashboard

    if sys.platform == "win32":
        import ctypes

        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SpawnItems.RDNA4SweetSpotTuner")
        except (AttributeError, OSError):
            pass
    from .signout import watch

    root = tk.Tk()
    Dashboard(root, controller)
    receiver = watch(controller)
    try:
        root.mainloop()
    finally:
        if receiver:
            receiver.close()
