"""A window that behaves like an editor: closing it opens a "Save?" box.

It saves and exits once the file given as argument exists.
"""
import os
import sys
import tkinter as tk

answer, saved = sys.argv[1], sys.argv[2]
root = tk.Tk()
root.title("Test editor")


def ask():
    box = tk.Toplevel(root)
    box.title("Save?")
    root.protocol("WM_DELETE_WINDOW", lambda: None)

    def poll():
        if os.path.exists(answer):
            box.destroy()
            root.withdraw()
            root.after(1000, finish)
        else:
            root.after(100, poll)
    poll()


def finish():
    with open(saved, "w") as f:
        f.write("saved")
    root.destroy()


root.protocol("WM_DELETE_WINDOW", ask)
root.mainloop()
