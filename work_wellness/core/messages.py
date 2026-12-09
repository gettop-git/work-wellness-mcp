"""Human-facing texts: pop-up notifications and the daily e-mail.

Design decision: the tracker uses fixed templates (fast, free, offline, no
model involved). In a chat, the MCP server does NOT write prose: it returns
structured facts (streak, achievements, deserves_break...) and Claude turns
them into a warm, personal answer. Code computes, the model phrases.

Several variants per message keep the notifications from feeling robotic.

Form of address: texts are written once, with the gendered words as
⟨feminine|masculine⟩; USER_GENDER in .env picks the form (default feminine).
"""

from __future__ import annotations

import random
import re

from .categories import LABELS_HE
from .insights import DailySummary, Recommendation

_GENDERED = re.compile(r"⟨([^|⟩]*)\|([^⟩]*)⟩")


def gendered(text: str, gender: str = "female") -> str:
    """Resolve ⟨feminine|masculine⟩ markers."""
    return _GENDERED.sub(lambda m: m.group(2) if gender == "male" else m.group(1), text)


def _fmt_minutes(minutes: float) -> str:
    m = int(round(minutes))
    if m < 60:
        return f"{m} דקות"
    h, r = divmod(m, 60)
    hours = "שעה" if h == 1 else ("שעתיים" if h == 2 else f"{h} שעות")
    return hours if r == 0 else f"{hours} ו-{r} דקות"


PRAISE = {
    "deep_focus": [
        "{focus} של ריכוז מלא ב{cat}. עבודה מרשימה!",
        "וואו, {focus} רצופים ב{cat} כמעט בלי הסחות. זה ריכוז אמיתי.",
        "{focus} של עבודה עמוקה ב{cat}. כל הכבוד על ההתמדה.",
    ],
    "great_focus_score": [
        "⟨את|אתה⟩ בקצב מצוין ⟨וממוקדת|וממוקד⟩ מאוד, ⟨ממשיכה|ממשיך⟩ ככה.",
        "ריכוז גבוה ומעט קפיצות בין חלונות. יפה מאוד.",
    ],
}

BREAK = {
    "stretch": [
        "מגיעה לך ביושר הפסקה של {mins} דקות: מתיחת צוואר וכתפיים ומבט למרחק.",
        "זה הזמן לקום ל-{mins} דקות, להתמתח ולהרפות את הכתפיים. הרווחת את זה.",
        "הפסקה קצרה של {mins} דקות תחזיר לך אנרגיה. מתיחות, מים, ונחזור.",
    ],
    "walk": [
        "{streak} ברצף, זה הרבה. ⟨קומי|קום⟩ לסיבוב קצר של {mins} דקות ⟨ושתי|ושתה⟩ כוס מים.",
        "⟨את עובדת|אתה עובד⟩ כבר {streak}. מגיעה לך הליכה קצרה של {mins} דקות, ביושר.",
    ],
    "meal": [
        "{streak} בלי הפסקה אמיתית. זה הזמן להפסקת אוכל של חצי שעה, הרחק מהמסך.",
        "עבדת קשה מאוד, {streak} ברצף. הגוף צריך ארוחה ומנוחה אמיתית עכשיו.",
    ],
}

# The eyes/wrists rest has different causes; the text must match the cause.
EYES = {
    "fatigue": [  # pace_drop / more_corrections
        "נראה שהקצב קצת ירד. {mins} דקות מנוחה לעיניים ולידיים יעשו פלאים.",
        "יש סימנים קלים של עייפות. {mins} דקות הרחק מהמסך, ⟨ותחזרי|ותחזור⟩ רעננ⟨ה|⟩.",
    ],
    "mouse": [  # mouse_heavy
        "הרבה עבודה עם העכבר. ⟨הרפי|הרפה⟩ את כף היד, ⟨סובבי|סובב⟩ את פרקי הידיים ⟨ומצמצי|ומצמץ⟩ כמה פעמים.",
        "כף היד עובדת קשה על העכבר. {mins} דקות של שחרור פרקי הידיים יעשו טוב.",
    ],
    "generic": [
        "העיניים עובדות קשה. כלל 20-20-20: ⟨הביטי|הבט⟩ 20 שניות למרחק של 6 מטרים.",
    ],
}

TITLES = {
    "stretch": "הגיע הזמן להפסקה קצרה",
    "walk": "זמן לקום ולזוז",
    "meal": "הפסקת אוכל",
    "eyes": "מנוחה לעיניים",
}

ACHIEVEMENT_LABELS = {
    "deep_focus": "סשן ריכוז עמוק של שעה ומעלה",
    "personal_best_focus": "שיא אישי חדש בריכוז",
    "healthy_rhythm": "קצב עבודה בריא, בלי מרתונים",
    "logged_breaks": "תיעדת לפחות 3 הפסקות",
    "great_day": "יום מאוזן ומצוין",
    "great_focus_score": "ציון ריכוז גבוה",
}

TIP_LABELS = {
    "too_many_long_streaks": "היו כמה רצפים ארוכים בלי הפסקה. ⟨נסי|נסה⟩ לעצור כל 50 דקות.",
    "marathon_session": "היה רצף של שעתיים ומעלה. כדאי לקבוע תזכורת לקום.",
    "scattered_attention": "הרבה קפיצות בין חלונות. אולי לנסות בלוקים של עבודה ממוקדת.",
    "few_breaks": "מעט הפסקות ביחס לזמן העבודה. הגוף והראש צריכים מנוחה.",
}


def achievement_label(code: str, gender: str = "female") -> str:
    return gendered(ACHIEVEMENT_LABELS.get(code, code), gender)


def tip_label(code: str, gender: str = "female") -> str:
    return gendered(TIP_LABELS.get(code, code), gender)


def _eyes_variants(rec: Recommendation) -> list[str]:
    if {"pace_drop", "more_corrections"} & set(rec.reasons):
        return EYES["fatigue"]
    if "mouse_heavy" in rec.reasons:
        return EYES["mouse"]
    return EYES["generic"]


def notification_text(rec: Recommendation, rng: random.Random | None = None,
                      gender: str = "female") -> tuple[str, str] | None:
    """Title and body for a pop-up, or None when nothing should be shown."""
    if rec.level not in TITLES:
        return None
    rng = rng or random.Random()
    facts = {
        "mins": rec.minutes,
        "streak": _fmt_minutes(rec.streak_minutes),
        "focus": _fmt_minutes(rec.focus_block_minutes),
        "cat": LABELS_HE.get(rec.focus_category or "other", "עבודה"),
    }
    variants = _eyes_variants(rec) if rec.level == "eyes" else BREAK[rec.level]
    parts = []
    if "deep_focus" in rec.achievements:
        parts.append(rng.choice(PRAISE["deep_focus"]).format(**facts))
    parts.append(rng.choice(variants).format(**facts))
    title = "כל הכבוד!" if "deep_focus" in rec.achievements else TITLES[rec.level]
    return title, gendered(" ".join(parts), gender)


def report_subject(summary: DailySummary) -> str:
    if summary.short_day:
        return f"סיכום יום העבודה שלך, {summary.date}: יום קצר"
    return f"סיכום יום העבודה שלך, {summary.date}: ציון {summary.wellness_score}/100"


def _opening(summary: DailySummary, name: str, gender: str = "female") -> str:
    hello = f"שלום {name}," if name else "שלום,"
    if summary.short_day:
        line = (f"זה היה יום עבודה קצר ({_fmt_minutes(summary.active_minutes)}), "
                "אז אין ציון היום. הנה המספרים בקצרה.")
    elif summary.wellness_score >= 80:
        line = "היה לך יום מצוין ומאוזן. ⟨את יכולה|אתה יכול⟩ להיות גאה בעצמך!"
    elif summary.wellness_score >= 60:
        line = "היה לך יום עבודה טוב. הנה מה שהלך טוב ומה אפשר לשפר מחר."
    else:
        line = "הנה סיכום היום, עם כמה רעיונות שיעזרו מחר להרגיש טוב יותר."
    return gendered(f"{hello}\n{line}", gender)


def report_lines(summary: DailySummary) -> list[tuple[str, str]]:
    if summary.focus_blocks:
        focus = (f"{summary.focus_blocks} (הארוך: {_fmt_minutes(summary.longest_focus_minutes)}"
                 f" ב{LABELS_HE.get(summary.longest_focus_category, 'עבודה')})")
    else:
        focus = "אין עדיין (נספר מ-25 דקות רצופות)"
    rows = [
        ("שעות פעילות", f"{summary.first_activity} עד {summary.last_activity}"),
        ("זמן עבודה פעיל", _fmt_minutes(summary.active_minutes)),
        ("הרצף הארוך ביותר", _fmt_minutes(summary.longest_streak_minutes)),
        ("הפסקות", f"{summary.auto_breaks} שזוהו, {summary.manual_breaks} שתיעדת"),
        ("סשנים של ריכוז", focus),
    ]
    if not summary.short_day:
        rows += [
            ("ציון ריכוז", f"{summary.focus_score}/100"),
            ("שעת שיא", summary.peak_hour),
            ("קצב הקלדה ממוצע", f"{summary.keys_per_min:g} הקשות לדקה"),
        ]
    if summary.mood_average is not None:
        rows.append(("מצב רוח ממוצע", f"{summary.mood_average}/5"))
    return rows


def report_text(summary: DailySummary, name: str = "", gender: str = "female") -> str:
    out = [_opening(summary, name, gender), ""]
    out += [f"• {k}: {v}" for k, v in report_lines(summary)]
    if summary.top_apps:
        out += ["", "התוכנות המובילות:"]
        out += [f"  {app}: {_fmt_minutes(m)}" for app, m in summary.top_apps]
    if summary.achievements:
        out += ["", "מגיעות לך מחמאות על:"]
        out += [f"  ★ {achievement_label(a, gender)}" for a in summary.achievements]
    if summary.tips:
        out += ["", "רעיונות למחר:"]
        out += [f"  - {tip_label(t, gender)}" for t in summary.tips]
    out += ["", "שיהיה ערב נעים ומנוחה טובה."]
    return "\n".join(out)


def report_html(summary: DailySummary, name: str = "", gender: str = "female") -> str:
    from html import escape

    opening = escape(_opening(summary, name, gender)).replace("\n", "<br>")
    rows = "".join(
        f"<tr><td style='padding:6px 10px;color:#555'>{escape(k)}</td>"
        f"<td style='padding:6px 10px'><b>{escape(v)}</b></td></tr>"
        for k, v in report_lines(summary)
    )
    apps = "".join(f"<li>{escape(a)}: {escape(_fmt_minutes(m))}</li>" for a, m in summary.top_apps)
    ach = "".join(f"<li>★ {escape(achievement_label(a, gender))}</li>" for a in summary.achievements)
    tips = "".join(f"<li>{escape(tip_label(t, gender))}</li>" for t in summary.tips)
    section = lambda title, items: f"<h3 style='margin:18px 0 6px'>{title}</h3><ul>{items}</ul>" if items else ""  # noqa: E731
    heading = "יום קצר" if summary.short_day else f"ציון היום: {summary.wellness_score}/100"
    return (
        "<div dir='rtl' style='font-family:Arial,sans-serif;font-size:15px;max-width:560px'>"
        f"<h2 style='margin:0 0 4px'>{heading}</h2>"
        f"<p>{opening}</p><table style='border-collapse:collapse'>{rows}</table>"
        f"{section('התוכנות המובילות', apps)}{section('מגיעות לך מחמאות על', ach)}"
        f"{section('רעיונות למחר', tips)}<p>שיהיה ערב נעים ומנוחה טובה.</p></div>"
    )
