"""Map a process name (e.g. "code.exe") to a kind of work.

Categories let insights speak about *kinds* of work ("90 minutes of coding")
instead of raw process names. Unknown apps fall into "other"; extend the
table freely.
"""

from __future__ import annotations

CATEGORIES: dict[str, tuple[str, ...]] = {
    "code": ("code", "pycharm", "idea", "webstorm", "rider", "clion", "devenv", "cursor",
             "sublime_text", "notepad++", "vim", "nvim", "android studio", "studio64", "zed"),
    "terminal": ("windowsterminal", "cmd", "powershell", "pwsh", "wt", "conhost", "git-bash",
                 "mintty", "wsl"),
    "browser": ("chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc"),
    "communication": ("outlook", "olk", "thunderbird", "slack", "whatsapp", "telegram",
                      "discord", "signal"),
    "meeting": ("zoom", "teams", "ms-teams", "webex", "skype"),
    "documents": ("winword", "excel", "powerpnt", "onenote", "acrobat", "acrord32", "notion",
                  "obsidian", "notepad", "wordpad", "sumatrapdf"),
    "design": ("figma", "photoshop", "illustrator", "inkscape", "gimp", "blender", "canva"),
}

LABELS_HE = {
    "code": "כתיבת קוד",
    "terminal": "טרמינל",
    "browser": "דפדפן",
    "communication": "תקשורת",
    "meeting": "פגישות",
    "documents": "מסמכים",
    "design": "עיצוב",
    "other": "אחר",
}


def normalize_app(process_name: str) -> str:
    name = (process_name or "unknown").strip().lower()
    return name[:-4] if name.endswith(".exe") else name


def categorize(process_name: str) -> str:
    app = normalize_app(process_name)
    # 64-bit builds add a suffix: pycharm64, idea64, webstorm64...
    candidates = (app, app[:-2]) if app.endswith(("64", "32")) else (app,)
    for name in candidates:
        for category, names in CATEGORIES.items():
            if name in names:
                return category
    return "other"
