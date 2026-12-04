"""Human-facing texts: pop-up notifications and the daily e-mail.

Design decision: the tracker uses fixed templates (fast, free, offline, no
model involved). In a chat, the MCP server does NOT write prose: it returns
structured facts (streak, achievements, deserves_break...) and Claude turns
them into a warm, personal answer. Code computes, the model phrases.

Several variants per message keep the notifications from feeling robotic.
Texts are addressed in the feminine form; edit them freely.
"""

from __future__ import annotations

import random

from .categories import LABELS_HE
from .insights import DailySummary, Recommendation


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
        "את בקצב מצוין וממוקדת מאוד, ממשיכה ככה.",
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
        "{streak} ברצף, זה הרבה. קומי לסיבוב קצר של {mins} דקות ושתי כוס מים.",
        "את עובדת כבר {streak}. מגיעה לך הליכה קצרה של {mins} דקות, ביושר.",
    ],
    "meal": [
        "{streak} בלי הפסקה אמיתית. זה הזמן להפסקת אוכל של חצי שעה, הרחק מהמסך.",
        "עבדת קשה מאוד, {streak} ברצף. הגוף צריך ארוחה ומנוחה אמיתית עכשיו.",
    ],
    "eyes": [
        "העיניים עובדות קשה. כלל 20-20-20: הביטי 20 שניות למרחק של 6 מטרים.",
        "נראה שהקצב קצת ירד. {mins} דקות מנוחה לעיניים ולידיים יעשו פלאים.",
        "הרבה עבודה עם העכבר. הרפי את כף היד, סובבי את פרקי הידיים ומצמצי כמה פעמים.",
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
    "too_many_long_streaks": "היו כמה רצפים ארוכים בלי הפסקה. נסי לעצור כל 50 דקות.",
    "marathon_session": "היה רצף של שעתיים ומעלה. כדאי לקבוע תזכורת לקום.",
    "scattered_attention": "הרבה קפיצות בין חלונות. אולי לנסות בלוקים של עבודה ממוקדת.",
    "few_breaks": "מעט הפסקות ביחס לזמן העבודה. הגוף והראש צריכים מנוחה.",
}


def notification_text(rec: Recommendation, rng: random.Random | None = None) -> tuple[str, str] | None:
    """Title and body for a pop-up, or None when nothing should be shown."""
    if rec.level not in BREAK:
        return None
    rng = rng or random.Random()
    facts = {
        "mins": rec.minutes,
        "streak": _fmt_minutes(rec.streak_minutes),
        "focus": _fmt_minutes(rec.focus_block_minutes),
        "cat": LABELS_HE.get(rec.focus_category or "other", "עבודה"),
    }
    parts = []
    if "deep_focus" in rec.achievements:
        parts.append(rng.choice(PRAISE["deep_focus"]).format(**facts))
    parts.append(rng.choice(BREAK[rec.level]).format(**facts))
    title = "כל הכבוד!" if "deep_focus" in rec.achievements else TITLES[rec.level]
    return title, " ".join(parts)


def report_subject(summary: DailySummary) -> str:
    return f"סיכום יום העבודה שלך, {summary.date}: ציון {summary.wellness_score}/100"


def _opening(summary: DailySummary, name: str) -> str:
    hello = f"שלום {name}," if name else "שלום,"
    if summary.wellness_score >= 80:
        line = "היה לך יום מצוין ומאוזן. את יכולה להיות גאה בעצמך!"
    elif summary.wellness_score >= 60:
        line = "היה לך יום עבודה טוב. הנה מה שהלך טוב ומה אפשר לשפר מחר."
    else:
        line = "היה יום עמוס. הנה הסיכום, עם כמה רעיונות שיעזרו מחר להרגיש טוב יותר."
    return f"{hello}\n{line}"


def report_lines(summary: DailySummary) -> list[tuple[str, str]]:
    rows = [
        ("שעות פעילות", f"{summary.first_activity} עד {summary.last_activity}"),
        ("זמן עבודה פעיל", _fmt_minutes(summary.active_minutes)),
        ("הרצף הארוך ביותר", _fmt_minutes(summary.longest_streak_minutes)),
        ("הפסקות", f"{summary.auto_breaks} שזוהו, {summary.manual_breaks} שתיעדת"),
        ("סשנים של ריכוז", f"{summary.focus_blocks} (הארוך: {_fmt_minutes(summary.longest_focus_minutes)}"
                           f" ב{LABELS_HE.get(summary.longest_focus_category, 'עבודה')})"),
        ("ציון ריכוז", f"{summary.focus_score}/100"),
        ("שעת שיא", summary.peak_hour),
        ("קצב הקלדה ממוצע", f"{summary.keys_per_min:g} הקשות לדקה"),
    ]
    if summary.mood_average is not None:
        rows.append(("מצב רוח ממוצע", f"{summary.mood_average}/5"))
    return rows


def report_text(summary: DailySummary, name: str = "") -> str:
    out = [_opening(summary, name), ""]
    out += [f"• {k}: {v}" for k, v in report_lines(summary)]
    if summary.top_apps:
        out += ["", "התוכנות המובילות:"]
        out += [f"  {app}: {_fmt_minutes(m)}" for app, m in summary.top_apps]
    if summary.achievements:
        out += ["", "מגיעות לך מחמאות על:"]
        out += [f"  ★ {ACHIEVEMENT_LABELS.get(a, a)}" for a in summary.achievements]
    if summary.tips:
        out += ["", "רעיונות למחר:"]
        out += [f"  - {TIP_LABELS.get(t, t)}" for t in summary.tips]
    out += ["", "שיהיה ערב נעים ומנוחה טובה."]
    return "\n".join(out)


def report_html(summary: DailySummary, name: str = "") -> str:
    from html import escape

    opening = escape(_opening(summary, name)).replace("\n", "<br>")
    rows = "".join(
        f"<tr><td style='padding:6px 10px;color:#555'>{escape(k)}</td>"
        f"<td style='padding:6px 10px'><b>{escape(v)}</b></td></tr>"
        for k, v in report_lines(summary)
    )
    apps = "".join(f"<li>{escape(a)}: {escape(_fmt_minutes(m))}</li>" for a, m in summary.top_apps)
    ach = "".join(f"<li>★ {escape(ACHIEVEMENT_LABELS.get(a, a))}</li>" for a in summary.achievements)
    tips = "".join(f"<li>{escape(TIP_LABELS.get(t, t))}</li>" for t in summary.tips)
    section = lambda title, items: f"<h3 style='margin:18px 0 6px'>{title}</h3><ul>{items}</ul>" if items else ""  # noqa: E731
    return (
        "<div dir='rtl' style='font-family:Arial,sans-serif;font-size:15px;max-width:560px'>"
        f"<h2 style='margin:0 0 4px'>ציון היום: {summary.wellness_score}/100</h2>"
        f"<p>{opening}</p><table style='border-collapse:collapse'>{rows}</table>"
        f"{section('התוכנות המובילות', apps)}{section('מגיעות לך מחמאות על', ach)}"
        f"{section('רעיונות למחר', tips)}<p>שיהיה ערב נעים ומנוחה טובה.</p></div>"
    )
