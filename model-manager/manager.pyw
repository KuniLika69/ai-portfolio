"""Менеджер локальных моделей: настройки models.ini, сервер llama.cpp (роутер, порт 8093) и подключение в Strata."""
import json, os, re, subprocess, threading, urllib.request, uuid, webbrowser
import tkinter as tk
import ctypes
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)  # чёткие шрифты на увеличенном масштабе
except Exception:
    pass
from tkinter import ttk, filedialog, messagebox

# ── Настройки: поменяй под свою машину или задай переменными окружения ──
HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.environ.get("MM_LLAMA_DIR", r"C:\llama.cpp")                          # папка с llama-server.exe
MODELS_DIR = os.environ.get("MM_MODELS_DIR", os.path.join(DIR, "models"))      # где лежат .gguf
INI = os.environ.get("MM_PRESET", os.path.join(HERE, "models.ini"))           # список моделей
EXE = os.path.join(DIR, "llama-server.exe")
LOG = os.path.join(HERE, "router.log")
ICON = os.path.join(HERE, "model-manager.ico")
PORT = int(os.environ.get("MM_PORT", "8093"))
URL = f"http://127.0.0.1:{PORT}"
# Strata (необязательно): если файла нет, синхронизация просто пропускается
STRATA = os.path.join(os.path.expanduser("~"), ".strata", "data", "model-providers.json")
STRATA_NAME = "Локальные модели (llama.cpp)"
NOWIN = 0x08000000  # CREATE_NO_WINDOW

HEADER = """version = 1

; ============================================================
;  Список локальных моделей для Strata (роутер llama.cpp, порт 8093).
;  Удобнее править через «Менеджер моделей» (Менеджер моделей).
;  Одновременно загружается одна модель; остальные видеокарту не занимают.
; ============================================================
"""

# поле: (подпись, подсказка)
HELP = {
    "model": ("Файл модели", "файл .gguf"),
    "mmproj": ("Файл для картинок", "mmproj-*.gguf — если модель понимает картинки; иначе пусто"),
    "c": ("Контекст", "сколько текста модель помнит. Больше — больше видеопамяти"),
    "temp": ("Температура", "0.2 — строго и точно, 1.0 — свободно и творчески"),
    "top-p": ("Top-p", "отсекает маловероятные слова (0.8–0.95)"),
    "top-k": ("Top-k", "из скольких вариантов выбирать слово (20–64)"),
    "repeat-penalty": ("Штраф за повторы", "1.0 — нет, 1.05–1.1 — меньше повторов"),
    "ngl": ("Слоёв на видеокарте", "99 = все. Меньше — влезет, но медленнее"),
    "ctk": ("Сжатие памяти контекста (ключи)", "q8_0 — норм, q4_0 — экономнее, f16 — без сжатия"),
    "ctv": ("Сжатие памяти контекста (значения)", "то же для значений"),
}
KNOWN = list(HELP)
CTX = ["4096", "8192", "16384", "32768", "49152", "65536", "98304", "131072"]
KV = ["", "q8_0", "q4_0", "f16"]


# ───────── models.ini ─────────
def read_ini():
    sections, cur, notes = [], None, []
    if not os.path.exists(INI):
        return [{"name": "*", "desc": "", "keys": {}}]
    for raw in open(INI, encoding="utf-8-sig"):
        ln = raw.strip()
        if not ln:
            notes = []; continue
        if ln.startswith((";", "#")):
            t = ln.lstrip(";# ").strip()
            if t and not t.startswith("=") and "Список локальных" not in t and "Удобнее править" not in t \
                    and "Одновременно загружается" not in t and "Общие настройки" not in t:
                notes.append(t)
            continue
        m = re.fullmatch(r"\[(.+)\]", ln)
        if m:
            cur = {"name": m.group(1).strip(), "desc": " ".join(notes), "keys": {}}
            sections.append(cur); notes = []; continue
        if "=" in ln and cur is not None:
            k, v = ln.split("=", 1); cur["keys"][k.strip()] = v.strip()
    if not any(s["name"] == "*" for s in sections):
        sections.insert(0, {"name": "*", "desc": "", "keys": {}})
    return sections


def write_ini(sections):
    out = [HEADER]
    for s in sorted(sections, key=lambda s: s["name"] != "*"):
        out.append("")
        if s["name"] == "*":
            out.append("; Общие настройки для всех моделей")
        elif s["desc"]:
            out.append("; " + s["desc"])
        out.append(f"[{s['name']}]")
        for k, v in s["keys"].items():
            if str(v).strip() != "":
                out.append(f"{k} = {v}")
    tmp = INI + ".tmp"
    open(tmp, "w", encoding="utf-8").write("\n".join(out) + "\n")
    if os.path.exists(INI):
        try:
            os.replace(INI, INI + ".bak")
        except OSError:
            pass
    os.replace(tmp, INI)


# ───────── сервер ─────────
def http(path, body=None, timeout=2):
    req = urllib.request.Request(URL + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"}, method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def ps(cmd):
    return subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                          encoding="utf-8", errors="ignore", creationflags=NOWIN).stdout


def stop_server():
    # роутер и запущенные им модели (другие llama-server на машине не трогаем)
    ps("$r = Get-CimInstance Win32_Process -Filter \"Name='llama-server.exe'\" | "
       "? { $_.CommandLine -match 'models-preset' }; "
       "$ids = @($r | % ProcessId); "
       "Get-CimInstance Win32_Process -Filter \"Name='llama-server.exe'\" | ? { $ids -contains $_.ParentProcessId } | "
       "% { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; "
       "$ids | % { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }")


def start_server():
    args = [EXE, "--models-preset", INI, "--models-max", "1", "--host", "127.0.0.1", "--port", str(PORT)]
    subprocess.Popen(args, cwd=DIR, stdout=subprocess.DEVNULL, stderr=open(LOG, "w"), creationflags=NOWIN)


def vram():
    try:
        o = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, creationflags=NOWIN).stdout.split(",")
        return int(o[0]), int(o[1])
    except Exception:
        return None


# ───────── Strata ─────────
def sync_strata(sections):
    """Подключение «Локальные модели» в Strata = список моделей из models.ini. Возвращает True, если что-то поменялось."""
    if not os.path.exists(STRATA):
        return False
    data = json.load(open(STRATA, encoding="utf-8"))
    base = f"{URL}/v1"
    conn = next((c for c in data if c.get("baseUrl") == base), None)
    if conn is None:
        conn = {"id": str(uuid.uuid4()), "kind": "custom", "provider": None, "name": STRATA_NAME, "baseUrl": base,
                "protocol": "openai-chat", "apiKey": "", "models": []}
        data.append(conn)
    old = {m["id"]: m for m in conn["models"]}
    models = []
    for s in sections:
        if s["name"] == "*":
            continue
        m = dict(old.get(s["name"], {"id": s["name"], "name": s["name"], "maxOutput": 8192, "reasoning": None}))
        c = s["keys"].get("c") or next((x["keys"].get("c") for x in sections if x["name"] == "*"), None)
        m["contextMax"] = int(c) if c and str(c).isdigit() else None
        m["vision"] = bool(s["keys"].get("mmproj"))
        models.append(m)
    if models == conn["models"]:
        return False
    conn["models"] = models
    tmp = STRATA + ".tmp"
    open(tmp, "w", encoding="utf-8").write(json.dumps(data, ensure_ascii=False, indent=2))
    os.replace(tmp, STRATA)
    return True


# ───────── окно (ретро Windows 98, чёрно-фиолетовое) ─────────
C = dict(
    desk="#0b0612",     # фон «рабочего стола»
    face="#24163a",     # кнопки и панели
    face2="#1a1029",    # фон окна
    field="#09050f",    # поля ввода
    text="#e9d5ff",     # обычный текст
    dim="#9d86c2",      # подсказки
    hot="#f0abfc",      # текст в полях
    sel="#7c3aed",      # выделение
    title1="#3b0764", title2="#c026d3",  # заголовок окна
    ok="#4ade80", bad="#f87171", warn="#fbbf24",
)
F = ("Tahoma", 9)
FB = ("Tahoma", 9, "bold")
FS = ("Tahoma", 8)
FX = ("Fixedsys", 12)
FM = ("Lucida Console", 9)
S = 1.0  # масштаб экрана (100% = 1.0), задаётся при запуске


def px(v):
    return int(v * S)


def btn(parent, text, cmd, w=None, bold=False):
    b = tk.Button(parent, text=text, command=cmd, font=FB if bold else F, bg=C["face"], fg=C["text"],
                  activebackground="#3b2560", activeforeground="white", relief="raised", bd=2,
                  padx=10, pady=2, cursor="hand2", disabledforeground="#5b4a78", highlightthickness=0)
    if w:
        b.config(width=w)
    return b


def sunken(parent, **kw):
    return tk.Frame(parent, bg=C["field"], relief="sunken", bd=2, **kw)


def entry(parent, var, width=None):
    e = tk.Entry(parent, textvariable=var, font=FM, bg=C["field"], fg=C["hot"], insertbackground=C["hot"],
                 relief="sunken", bd=2, selectbackground=C["sel"], selectforeground="white", highlightthickness=0)
    if width:
        e.config(width=width)
    return e


class Win98Bar(tk.Canvas):
    """Полоса заголовка с градиентом и кнопками _ □ ×."""
    def __init__(self, parent, title, on_close):
        super().__init__(parent, height=px(26), bg=C["title1"], highlightthickness=0)
        self.title, self.on_close = title, on_close
        self.bind("<Configure>", lambda e: self.draw())

    def draw(self):
        self.delete("all")
        w = self.winfo_width()
        a, b = [int(C["title1"][i:i + 2], 16) for i in (1, 3, 5)], [int(C["title2"][i:i + 2], 16) for i in (1, 3, 5)]
        H = px(26)
        for x in range(0, w, 4):
            t = x / max(w, 1)
            col = "#%02x%02x%02x" % tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))
            self.create_rectangle(x, 0, x + 4, H, fill=col, outline=col)
        self.create_text(px(28), H // 2, text=self.title, anchor="w", fill="white", font=FX)
        self.create_rectangle(px(7), px(6), px(21), px(20), fill=C["hot"], outline="white")
        self.create_rectangle(px(10), px(9), px(18), px(17), fill=C["title1"], outline="")
        for i, ch in enumerate(("×", "□", "_")):
            x, bw = w - px(22) - i * px(20), px(17)
            top, bot = px(4), px(22)
            self.create_rectangle(x, top, x + bw, bot, fill=C["face"], outline="#6b4fa0")
            self.create_line(x, bot, x + bw, bot, x + bw, top, fill="#000000")
            self.create_text(x + bw // 2, (top + bot) // 2, text=ch, fill=C["text"], font=FS)
            if ch == "×":
                r = self.create_rectangle(x, top, x + bw, bot, outline="", fill="")
                self.tag_bind(r, "<Button-1>", lambda e: self.on_close())


class BlockBar(tk.Canvas):
    """Индикатор из квадратиков, как прогресс-бар в Win98."""
    def __init__(self, parent, blocks=24):
        super().__init__(parent, width=px(blocks * 9 + 6), height=px(16), bg=C["field"], highlightthickness=0,
                         relief="sunken", bd=2)
        self.blocks, self.value = blocks, 0

    def set(self, frac):
        self.value = frac; self.delete("all")
        n = round(frac * self.blocks)
        for i in range(n):
            col = C["sel"] if i < self.blocks * 0.75 else (C["warn"] if i < self.blocks * 0.9 else C["bad"])
            self.create_rectangle(px(3 + i * 9), px(3), px(3 + i * 9 + 7), px(13), fill=col, outline="")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        global S
        S = self.winfo_fpixels("1i") / 96
        self.title("Менеджер моделей")
        try:
            self.iconbitmap(ICON)
        except Exception:
            pass
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(px(1000), int(sw * 0.9)), min(px(740), int(sh * 0.88))
        self.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 2 - px(20))}"); self.minsize(min(px(860), w), min(px(600), h))
        self.configure(bg=C["desk"])
        self.option_add("*Font", F)
        self.status, self.server_up, self.cur = {}, False, None
        self.sections = read_ini()
        self._build()
        self.refresh_list()
        self.select(1 if len(self.sections) > 1 else 0)
        self.after(200, self.poll)
        threading.Thread(target=self._autostart, daemon=True).start()
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    # ── каркас ──
    def _build(self):
        win = tk.Frame(self, bg=C["face2"], relief="raised", bd=3)
        win.pack(fill="both", expand=True, padx=8, pady=8)
        Win98Bar(win, "Менеджер моделей.exe", self.on_close).pack(fill="x")

        menu = tk.Frame(win, bg=C["face2"]); menu.pack(fill="x", padx=4, pady=(4, 2))
        for t, cmd in (("Файл ▸ Добавить модель", self.add_model), ("Сервер ▸ Перезапустить", self.restart),
                       ("Чат в браузере", lambda: webbrowser.open(URL)), ("Strata ▸ Синхронизировать", self.sync_now)):
            b = tk.Label(menu, text=t, bg=C["face2"], fg=C["text"], padx=8, pady=2, cursor="hand2")
            b.pack(side="left")
            b.bind("<Enter>", lambda e, b=b: b.config(bg=C["sel"], fg="white"))
            b.bind("<Leave>", lambda e, b=b: b.config(bg=C["face2"], fg=C["text"]))
            b.bind("<Button-1>", lambda e, cmd=cmd: cmd())
        tk.Frame(win, height=2, bg="#000000").pack(fill="x", padx=4)
        tk.Frame(win, height=1, bg="#5b3d8a").pack(fill="x", padx=4)

        body = tk.Frame(win, bg=C["face2"]); body.pack(fill="both", expand=True, padx=8, pady=8)

        # слева — список моделей
        left = tk.Frame(body, bg=C["face2"]); left.pack(side="left", fill="y")
        tk.Label(left, text="C:\\МОДЕЛИ>", font=FX, bg=C["face2"], fg=C["hot"]).pack(anchor="w", pady=(0, 4))
        box = sunken(left); box.pack(fill="y", expand=True)
        self.lst = tk.Listbox(box, font=FM, width=24, bg=C["field"], fg=C["text"], bd=0, highlightthickness=0,
                              selectbackground=C["sel"], selectforeground="white", activestyle="none")
        self.lst.pack(fill="both", expand=True, padx=2, pady=2)
        self.lst.bind("<<ListboxSelect>>", lambda e: self._on_pick())
        bb = tk.Frame(left, bg=C["face2"]); bb.pack(fill="x", pady=(8, 0))
        btn(bb, "+ Добавить", self.add_model).pack(side="left", fill="x", expand=True)
        btn(bb, "Удалить", self.delete_model).pack(side="left", fill="x", expand=True, padx=(6, 0))

        # справа — «групповая рамка» с настройками
        self.card = tk.LabelFrame(body, text=" Свойства ", font=FB, bg=C["face2"], fg=C["hot"], relief="groove", bd=2,
                                  padx=12, pady=8)
        self.card.pack(side="left", fill="both", expand=True, padx=(12, 0))

        # строка состояния
        sb = tk.Frame(win, bg=C["face2"]); sb.pack(fill="x", padx=4, pady=(0, 4))
        p1 = tk.Frame(sb, bg=C["face2"], relief="sunken", bd=1); p1.pack(side="left", padx=(0, 4))
        self.srv_lbl = tk.Label(p1, text="■ Сервер: проверяю…", bg=C["face2"], fg=C["warn"], padx=6); self.srv_lbl.pack()
        p2 = tk.Frame(sb, bg=C["face2"], relief="sunken", bd=1); p2.pack(side="left", padx=(0, 4))
        tk.Label(p2, text="Видеопамять:", bg=C["face2"], fg=C["text"], padx=6).pack(side="left")
        self.vbar = BlockBar(p2); self.vbar.pack(side="left", pady=2)
        self.vlbl = tk.Label(p2, text="", bg=C["face2"], fg=C["text"], padx=6); self.vlbl.pack(side="left")
        p3 = tk.Frame(sb, bg=C["face2"], relief="sunken", bd=1); p3.pack(side="left", fill="x", expand=True)
        self.msg = tk.Label(p3, text=f"Порт {PORT}", bg=C["face2"], fg=C["dim"], padx=6, anchor="w"); self.msg.pack(fill="x")

    # ── список ──
    def refresh_list(self):
        sel = self.cur["name"] if self.cur else None
        self.lst.delete(0, "end")
        for s in self.sections:
            if s["name"] == "*":
                self.lst.insert("end", " ⚙ Общие настройки")
            else:
                st = self.status.get(s["name"], "")
                mark = {"loaded": "●", "loading": "◐"}.get(st, "○")
                self.lst.insert("end", f" {mark} {s['name']}")
                if st == "loaded":
                    self.lst.itemconfig("end", fg=C["ok"])
                elif st == "loading":
                    self.lst.itemconfig("end", fg=C["warn"])
        for i, s in enumerate(self.sections):
            if s["name"] == sel:
                self.lst.selection_set(i)

    def select(self, i):
        self.lst.selection_clear(0, "end"); self.lst.selection_set(i); self.lst.see(i)
        self.show(self.sections[i])

    def _on_pick(self):
        sel = self.lst.curselection()
        if sel and self.sections[sel[0]] is not self.cur:
            self.show(self.sections[sel[0]])

    # ── карточка ──
    def show(self, sec):
        for w in self.card.winfo_children():
            w.destroy()
        self.cur, self.vars = sec, {}
        is_g = sec["name"] == "*"
        self.card.config(text=" Общие настройки " if is_g else f" Свойства: {sec['name']} ")
        head = tk.Frame(self.card, bg=C["face2"]); head.pack(fill="x")
        tk.Label(head, text=("Для всех моделей, если у модели не задано своё" if is_g else
                             "Пустое поле = взять из общих настроек"), bg=C["face2"], fg=C["dim"], font=FS).pack(side="left")
        if not is_g:
            self.unload_btn = btn(head, "■ Выгрузить", lambda: self.load(False)); self.unload_btn.pack(side="right")
            self.load_btn = btn(head, "▶ Загрузить", lambda: self.load(True)); self.load_btn.pack(side="right", padx=6)

        grid = tk.Frame(self.card, bg=C["face2"]); grid.pack(fill="x", pady=(8, 0))
        grid.columnconfigure(1, weight=1)
        r, keys = 0, sec["keys"]
        if not is_g:
            self.vars["desc"] = tk.StringVar(value=sec.get("desc", ""))
            self._row(grid, r, "Описание", "для себя: зачем эта модель", entry(grid, self.vars["desc"])); r += 1
            for k in ("model", "mmproj"):
                v = tk.StringVar(value=keys.get(k, "")); self.vars[k] = v
                f = tk.Frame(grid, bg=C["face2"])
                entry(f, v).pack(side="left", fill="x", expand=True)
                btn(f, "...", lambda v=v: self._browse(v)).pack(side="left", padx=(4, 0))
                self._row(grid, r, *HELP[k], f); r += 1
        v = tk.StringVar(value=keys.get("c", "")); self.vars["c"] = v
        self._row(grid, r, *HELP["c"], self._choice(grid, v, [""] + CTX, editable=True), sticky="w"); r += 1
        for k, lo, hi, res in (("temp", 0, 2, 0.05), ("top-p", 0, 1, 0.01), ("repeat-penalty", 1, 1.5, 0.01)):
            self._slider(grid, r, k, keys.get(k, ""), lo, hi, res); r += 1
        for k in ("top-k", "ngl"):
            v = tk.StringVar(value=keys.get(k, "")); self.vars[k] = v
            sp = tk.Spinbox(grid, textvariable=v, from_=0, to=999, width=8, font=FM, bg=C["field"], fg=C["hot"],
                            buttonbackground=C["face"], relief="sunken", bd=2, insertbackground=C["hot"],
                            highlightthickness=0)
            v.set(keys.get(k, ""))
            self._row(grid, r, *HELP[k], sp, sticky="w"); r += 1
        for k in ("ctk", "ctv"):
            v = tk.StringVar(value=keys.get(k, "")); self.vars[k] = v
            self._row(grid, r, *HELP[k], self._choice(grid, v, KV), sticky="w"); r += 1

        tk.Label(self.card, text="Дополнительно — любые флаги llama-server без «--», по одному в строке: имя = значение",
                 bg=C["face2"], fg=C["dim"], font=FS).pack(anchor="w", pady=(10, 2))
        box = sunken(self.card); box.pack(fill="x")
        self.extra = tk.Text(box, height=3, font=FM, bg=C["field"], fg=C["hot"], insertbackground=C["hot"], bd=0,
                             highlightthickness=0, selectbackground=C["sel"])
        self.extra.insert("1.0", "\n".join(f"{k} = {v}" for k, v in keys.items() if k not in KNOWN))
        self.extra.pack(fill="x", padx=2, pady=2)

        bottom = tk.Frame(self.card, bg=C["face2"]); bottom.pack(fill="x", pady=(12, 0))
        btn(bottom, "  OK — Сохранить и применить  ", self.save, bold=True).pack(side="right")
        btn(bottom, "Отмена", lambda: self.show(self.cur)).pack(side="right", padx=6)
        self._update_buttons()

    def _row(self, grid, r, label, hint, widget, sticky="we"):
        lf = tk.Frame(grid, bg=C["face2"]); lf.grid(row=r, column=0, sticky="nw", pady=3, padx=(0, 12))
        tk.Label(lf, text=label, bg=C["face2"], fg=C["text"], font=FB).pack(anchor="w")
        tk.Label(lf, text=hint, bg=C["face2"], fg=C["dim"], font=FS, wraplength=px(210), justify="left").pack(anchor="w")
        widget.grid(row=r, column=1, sticky=sticky, pady=3)

    def _choice(self, parent, var, values, editable=False):
        f = tk.Frame(parent, bg=C["face2"])
        if editable:
            entry(f, var, width=10).pack(side="left")
            mb = tk.Menubutton(f, text=" ▼ ", bg=C["face"], fg=C["text"], activebackground=C["sel"], relief="raised",
                               bd=2, font=F, cursor="hand2")
            m = tk.Menu(mb, tearoff=0, bg=C["face"], fg=C["text"], activebackground=C["sel"], activeforeground="white", font=FM)
            for x in values:
                m.add_command(label=x or "(по умолчанию)", command=lambda x=x: var.set(x))
            mb["menu"] = m; mb.pack(side="left", padx=(4, 0))
            return f
        if not var.get():
            var.set("")
        om = tk.OptionMenu(f, var, *[x if x else "(по умолчанию)" for x in values],
                           command=lambda x: var.set("" if x == "(по умолчанию)" else x))
        om.config(bg=C["face"], fg=C["text"], activebackground=C["sel"], activeforeground="white", relief="raised",
                  bd=2, highlightthickness=0, font=F, width=14 if not editable else 3, indicatoron=True)
        om["menu"].config(bg=C["face"], fg=C["text"], activebackground=C["sel"], activeforeground="white", font=FM)
        om.pack(side="left", padx=(4 if editable else 0, 0))
        return f

    def _slider(self, grid, r, k, val, lo, hi, res):
        v = tk.StringVar(value=val); self.vars[k] = v
        f = tk.Frame(grid, bg=C["face2"])
        sc = tk.Scale(f, from_=lo, to=hi, resolution=res, orient="horizontal", showvalue=False, bg=C["face"],
                      troughcolor=C["field"], activebackground=C["sel"], highlightthickness=0, relief="sunken", bd=2,
                      sliderrelief="raised", sliderlength=px(18), width=px(14),
                      command=lambda x, v=v: v.set(f"{float(x):g}"))
        try:
            sc.set(float(val))
        except ValueError:
            sc.set(lo)
        if val == "":
            v.set("")
        sc.pack(side="left", fill="x", expand=True)
        e = entry(f, v, width=6); e.pack(side="left", padx=(6, 0))
        e.bind("<FocusOut>", lambda _e: self._sync_scale(sc, v))
        e.bind("<Return>", lambda _e: self._sync_scale(sc, v))
        btn(f, "×", lambda: v.set("")).pack(side="left", padx=(4, 0))
        self._row(grid, r, *HELP[k], f)

    @staticmethod
    def _sync_scale(sc, v):
        try:
            sc.set(float(v.get()))
        except ValueError:
            pass

    def _browse(self, var):
        p = filedialog.askopenfilename(title="Файл модели", filetypes=[("GGUF", "*.gguf")],
                                       initialdir=os.path.dirname(var.get()) or MODELS_DIR)
        if p:
            var.set(os.path.normpath(p))

    def _collect(self):
        keys = {}
        for k in KNOWN:
            if k in self.vars and self.vars[k].get().strip():
                keys[k] = self.vars[k].get().strip()
        for ln in self.extra.get("1.0", "end").splitlines():
            if "=" in ln:
                k, v = ln.split("=", 1)
                if k.strip():
                    keys[k.strip()] = v.strip()
        return keys

    def say(self, text, col=None):
        self.msg.config(text=text, fg=col or C["dim"])

    # ── действия ──
    def save(self):
        sec, keys = self.cur, self._collect()
        if sec["name"] != "*":
            if not keys.get("model") or not os.path.exists(keys["model"]):
                messagebox.showerror("Ошибка", "Файл модели не найден. Выбери .gguf кнопкой «...»."); return
            if keys.get("mmproj") and not os.path.exists(keys["mmproj"]):
                messagebox.showerror("Ошибка", "Файл для картинок не найден."); return
            sec["desc"] = self.vars["desc"].get().strip()
        sec["keys"] = keys
        write_ini(self.sections)
        changed = sync_strata(self.sections)
        loaded = [n for n, st in self.status.items() if st in ("loaded", "loading")]
        tail = " Перезапусти Strata, чтобы увидеть изменения." if changed else ""
        if self.server_up:
            if loaded and not messagebox.askyesno("Применить?", "Сохранено. Чтобы применить, нужно перезапустить сервер — "
                                                  f"загруженная модель ({', '.join(loaded)}) выгрузится. Перезапустить сейчас?"):
                self.say("Сохранено. Применится после перезапуска сервера." + tail, C["warn"]); return
            self.restart()
        self.say("Сохранено и применено." + tail, C["ok"])

    def sync_now(self):
        changed = sync_strata(self.sections)
        self.say("Strata: список обновлён — перезапусти Strata." if changed else "Strata: уже всё совпадает.", C["ok"])

    def add_model(self):
        p = filedialog.askopenfilename(title="Выбери файл модели .gguf", filetypes=[("GGUF", "*.gguf")],
                                       initialdir=MODELS_DIR)
        if not p:
            return
        p = os.path.normpath(p)
        if os.path.basename(p).lower().startswith("mmproj"):
            messagebox.showerror("Ошибка", "Это файл для картинок, а не сама модель. Выбери основной .gguf."); return
        name = re.sub(r"[^a-z0-9.-]+", "-", os.path.splitext(os.path.basename(p))[0].lower()).strip("-")
        name = re.sub(r"-\d{5}-of-\d{5}$", "", name)
        base, i = name, 2
        while any(s["name"] == name for s in self.sections):
            name = f"{base}-{i}"; i += 1
        mm = [f for f in os.listdir(os.path.dirname(p)) if f.lower().startswith("mmproj") and f.endswith(".gguf")]
        keys = {"model": p, "c": "32768"}
        if mm:
            keys["mmproj"] = os.path.join(os.path.dirname(p), sorted(mm, key=lambda f: ("f16" not in f.lower(), f))[0])
        self.sections.append({"name": name, "desc": "", "keys": keys})
        self.refresh_list(); self.select(len(self.sections) - 1)
        self.say(f"Новая модель «{name}». Проверь настройки и нажми OK.", C["warn"])

    def delete_model(self):
        if not self.cur or self.cur["name"] == "*":
            return
        n = self.cur["name"]
        if not messagebox.askyesno("Удалить?", f"Убрать «{n}» из списка? Файл модели на диске останется."):
            return
        self.sections = [s for s in self.sections if s["name"] != n]
        write_ini(self.sections); changed = sync_strata(self.sections)
        self.cur = None; self.refresh_list(); self.select(0)
        if self.server_up:
            self.restart()
        self.say(f"«{n}» убрана." + (" Перезапусти Strata." if changed else ""), C["ok"])

    def load(self, on):
        n = self.cur["name"]
        self.status[n] = "loading" if on else "unloaded"; self.refresh_list(); self._update_buttons()
        self.say(("Загружаю " if on else "Выгружаю ") + n + "…", C["warn"])
        threading.Thread(target=lambda: self._try(lambda: http("/models/load" if on else "/models/unload",
                                                                {"model": n}, timeout=10)), daemon=True).start()

    def restart(self):
        self.srv_lbl.config(text="■ Сервер: перезапуск…", fg=C["warn"])
        threading.Thread(target=lambda: (stop_server(), start_server()), daemon=True).start()

    def _autostart(self):
        try:
            http("/health")
        except Exception:
            start_server()

    @staticmethod
    def _try(f):
        try:
            return f()
        except Exception:
            return None

    # ── опрос ──
    def poll(self):
        def work():
            st, up = {}, False
            try:
                for m in http("/v1/models").get("data", []):
                    st[m["id"]] = (m.get("status") or {}).get("value", "")
                up = True
            except Exception:
                pass
            vr = vram()
            self.after(0, lambda: self._apply(st, up, vr))
        threading.Thread(target=work, daemon=True).start()
        self.after(2500, self.poll)

    def _apply(self, st, up, vr):
        if st != self.status:
            self.status = st; self.refresh_list()
        t = self.msg.cget("text")
        for pre, want, done in (("Загружаю ", "loaded", "загружена ✓"), ("Выгружаю ", "unloaded", "выгружена ✓")):
            if t.startswith(pre):
                n = t[len(pre):].rstrip("…")
                if st.get(n, "unloaded") == want:
                    self.say(f"{n} {done}", C["ok"])
        self.server_up = up
        self.srv_lbl.config(text="■ Сервер: работает" if up else "■ Сервер: выключен", fg=C["ok"] if up else C["bad"])
        if vr:
            self.vbar.set(vr[0] / vr[1])
            self.vlbl.config(text=f"{vr[0] / 1024:.1f} / {vr[1] / 1024:.0f} ГБ")
        self._update_buttons()

    def _update_buttons(self):
        if not hasattr(self, "load_btn") or not self.load_btn.winfo_exists():
            return
        st = self.status.get(self.cur["name"], "")
        self.load_btn.config(state="normal" if self.server_up and st not in ("loaded", "loading") else "disabled")
        self.unload_btn.config(state="normal" if self.server_up and st in ("loaded", "loading") else "disabled")

    def on_close(self):
        self.destroy()  # сервер продолжает работать в фоне


if __name__ == "__main__":
    App().mainloop()
