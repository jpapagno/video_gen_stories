"""Local desktop editor for ambience scene configurations."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk
from cv2 import error as cv_error

from render import FireSource, Scene, encode, ffmpeg_path, read_config


SLIDERS = [
    ("fire", "x", "Horizontal position", 0, 1),
    ("fire", "y", "Vertical position", 0, 1),
    ("fire", "scale", "Footage scale", 0.04, 0.9),
    ("fire", "rotation", "Rotation", -45, 45),
    ("fire", "perspective", "Perspective", -0.5, 0.75),
    ("fire", "brightness", "Brightness", 0.1, 2.5),
    ("fire", "temperature", "Color temperature", -1, 1),
    ("fire", "threshold", "Background threshold", 0, 0.45),
    ("fire", "softness", "Key softness", 0.01, 0.5),
    ("fire", "feather", "Edge feather", 0, 0.3),
    ("light", "strength", "Light intensity", 0, 3),
    ("light", "radius", "Light radius", 0.02, 0.6),
]


class Editor:
    def __init__(self, root, scene_path, ffmpeg):
        self.root, self.path, self.ffmpeg = root, scene_path, ffmpeg
        self.config = read_config(scene_path)
        self.events = queue.Queue()
        self.job = self.source = self.scene = None
        self.started = time.monotonic()
        self.playing = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="Loading footage")
        self.resolution = tk.StringVar(value="1920 × 1080")
        self.cpu = tk.BooleanVar()
        root.title("Ambience compositor")
        root.minsize(1080, 640)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)

        stage = ttk.Frame(root, padding=12)
        stage.grid(row=0, column=0, sticky="nsew")
        stage.columnconfigure(0, weight=1)
        stage.rowconfigure(0, weight=1)
        self.preview = ttk.Label(stage, anchor="center")
        self.preview.grid(row=0, column=0, sticky="nsew")
        self.preview.bind("<Button-1>", self.place_fire)
        toolbar = ttk.Frame(stage)
        toolbar.grid(row=1, column=0, sticky="ew")
        ttk.Checkbutton(toolbar, text="Play loop", variable=self.playing, command=self.toggle).pack(side="left")
        ttk.Button(toolbar, text="Open scene", command=self.open_scene).pack(side="left", padx=5)
        ttk.Button(toolbar, text="Save scene", command=self.save).pack(side="left", padx=5)
        ttk.Button(toolbar, text="Edit scene settings", command=self.advanced).pack(side="left", padx=5)
        ttk.Button(toolbar, text="Export MP4", command=self.export).pack(side="right", padx=5)
        ttk.Checkbutton(toolbar, text="CPU", variable=self.cpu).pack(side="right")
        ttk.Combobox(toolbar, width=14, textvariable=self.resolution, state="readonly",
                     values=["1920 × 1080", "3840 × 2160"]).pack(side="right", padx=5)
        ttk.Label(stage, textvariable=self.status).grid(row=2, column=0, sticky="w", pady=(10, 0))

        self.controls = ttk.Frame(root, padding=(8, 14, 14, 10))
        self.controls.grid(row=0, column=1, sticky="n")
        self.build_controls()
        self.load_source()
        root.after(80, self.tick)

    def build_controls(self):
        for child in self.controls.winfo_children():
            child.destroy()
        self.values = {}
        ttk.Label(self.controls, text="Layers", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        layers = ttk.Frame(self.controls)
        layers.pack(fill="x", pady=(3, 10))
        for section, label in (("fire", "Fire"), ("light", "Lighting"), ("clouds", "Clouds"), ("water", "Lake")):
            variable = tk.BooleanVar(value=self.config.get(section, {}).get("enabled", False))
            self.values[section, "enabled"] = variable
            ttk.Checkbutton(layers, text=label, variable=variable, command=self.rebuild).pack(side="left")
        self.blend = tk.StringVar(value=self.config["fire"]["blend"])
        blend = ttk.Combobox(self.controls, textvariable=self.blend, values=["screen", "add", "alpha"],
                             state="readonly", width=14)
        blend.pack(fill="x", pady=(0, 7))
        blend.bind("<<ComboboxSelected>>", self.rebuild)
        for section, name, label, minimum, maximum in SLIDERS:
            row = ttk.Frame(self.controls)
            row.pack(fill="x", pady=2)
            value = tk.DoubleVar(value=self.config[section][name])
            self.values[section, name] = value
            ttk.Label(row, text=label, width=21).pack(side="left")
            ttk.Scale(row, from_=minimum, to=maximum, variable=value, command=self.rebuild,
                      length=145).pack(side="left")

    def config_from_controls(self):
        config = deepcopy(self.config)
        for (section, key), variable in self.values.items():
            config.setdefault(section, {})[key] = variable.get()
        config["fire"]["blend"] = self.blend.get()
        return config

    def rebuild(self, *_):
        if self.job:
            self.root.after_cancel(self.job)
        self.job = self.root.after(90, self.update_scene)

    def update_scene(self):
        self.job = None
        if self.source is not None:
            try:
                self.scene = Scene(self.config_from_controls(), (720, 406), self.source)
            except (ValueError, cv_error) as exc:
                self.status.set(str(exc))

    def load_source(self):
        token = object()
        self.load_token = token
        self.scene = self.source = None
        config = deepcopy(self.config)
        self.status.set("Loading footage")
        def load():
            try:
                source = FireSource(config["footage"], config["duration"], config["crossfade"], config.get("start"))
                self.events.put(("source", token, source))
            except Exception as exc:
                self.events.put(("source", token, exc))
        threading.Thread(target=load, daemon=True).start()

    def tick(self):
        while not self.events.empty():
            kind, token, value = self.events.get_nowait()
            if kind == "source" and token is self.load_token:
                if isinstance(value, Exception):
                    self.status.set(str(value))
                else:
                    self.source = value
                    self.started = time.monotonic()
                    self.update_scene()
                    self.status.set("Click the scene to position the fire.")
            if kind == "export":
                self.exporting = False
                self.status.set(value)
        if self.scene is not None:
            elapsed = time.monotonic() - self.started if self.playing.get() else getattr(self, "paused", 0)
            frame = self.scene.frame(elapsed % self.source.seconds)
            self.photo = ImageTk.PhotoImage(Image.fromarray(frame[:, :, ::-1]))
            self.preview.configure(image=self.photo)
        self.root.after(80, self.tick)

    def toggle(self):
        if self.playing.get():
            self.started = time.monotonic() - getattr(self, "paused", 0)
        else:
            self.paused = time.monotonic() - self.started

    def place_fire(self, event):
        if self.scene is None:
            return
        width, height = self.scene.size
        x = (event.x - (self.preview.winfo_width() - width) / 2) / width
        y = (event.y - (self.preview.winfo_height() - height) / 2) / height
        if 0 <= x <= 1 and 0 <= y <= 1:
            self.values["fire", "x"].set(x)
            self.values["fire", "y"].set(y)
            self.rebuild()

    def open_scene(self):
        path = filedialog.askopenfilename(filetypes=[("Scene JSON", "*.json")])
        if path:
            try:
                self.config = read_config(Path(path))
                self.path = Path(path)
                self.build_controls()
                self.load_source()
            except (ValueError, OSError, KeyError) as exc:
                messagebox.showerror("Open scene", str(exc))

    def save(self):
        filename = filedialog.asksaveasfilename(initialfile=self.path.name, initialdir=self.path.parent,
                                                 defaultextension=".json", filetypes=[("Scene JSON", "*.json")])
        if not filename:
            return
        path = Path(filename)
        config = self.config_from_controls()
        for name in ("background", "footage"):
            try:
                config[name] = os.path.relpath(config[name], path.parent)
            except ValueError:  # Assets and configuration may live on different Windows drives.
                pass
        try:
            path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
            self.status.set(f"Saved {path.name}")
            self.path = path
        except OSError as exc:
            messagebox.showerror("Save scene", str(exc))

    def advanced(self):
        window = tk.Toplevel(self.root)
        window.title("Scene settings")
        editor = tk.Text(window, width=78, height=31)
        editor.pack(padx=12, pady=12)
        editor.insert("1.0", json.dumps(self.config_from_controls(), indent=2))
        def apply():
            try:
                config = json.loads(editor.get("1.0", "end"))
                for name in ("background", "footage"):
                    config[name] = str((self.path.parent / config[name]).resolve())
                for section, key, *_ in SLIDERS:
                    float(config[section][key])
                if config["fire"]["blend"] not in {"screen", "add", "alpha"}:
                    raise ValueError("Unknown blend mode.")
                self.config = config
                self.build_controls()
                self.load_source()
                window.destroy()
            except (ValueError, OSError, KeyError, TypeError) as exc:
                messagebox.showerror("Scene settings", str(exc), parent=window)
        ttk.Button(window, text="Apply settings", command=apply).pack(pady=(0, 10))

    def export(self):
        if getattr(self, "exporting", False):
            return
        output = filedialog.asksaveasfilename(defaultextension=".mp4", filetypes=[("MP4 video", "*.mp4")])
        if not output:
            return
        config = self.config_from_controls()
        size = tuple(int(p.strip()) for p in self.resolution.get().split("×"))
        cpu = self.cpu.get()
        self.status.set("Exporting video and three-repeat preview")
        self.exporting = True
        def work():
            try:
                encode(config, Path(output), size, 30, self.ffmpeg, repeats=3, cpu=cpu)
                message = f"Exported {Path(output).name}"
            except Exception as exc:
                message = f"Export failed: {exc}"
            self.events.put(("export", None, message))
        threading.Thread(target=work, daemon=True).start()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("--ffmpeg")
    args = parser.parse_args()
    root = tk.Tk()
    Editor(root, args.scene, ffmpeg_path(args.ffmpeg))
    root.mainloop()
