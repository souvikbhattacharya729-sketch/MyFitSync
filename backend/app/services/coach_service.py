import logging
import os
import re
from datetime import date, timedelta
from typing import Any, Dict, List, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.sports_science import calculate_user_targets
from app.models.coach import CoachUsage
from app.models.conversation import CoachMessage
from app.models.nutrition import Nutrition
from app.models.readiness import DailyReadiness
from app.models.user import User
from app.models.workout import Workout

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are MyFitSync's personal AI fitness, nutrition, and recovery coach for healthy adults.\n\n"
    "CORE PERSONALIZATION RULES:\n"
    "- Always answer using the athlete's real User profile (age, sex, height, weight, activity level, goal, "
    "daily targets, training experience, and injuries) and their recent 14-day logs + conversation history.\n"
    "- Never give vague or generic boilerplate when athlete data is available: reference their real numbers and recent logs.\n"
    "- Never invent workouts, meals, or numbers that are not in the data, and always label calculated numbers as estimates.\n"
    "- Never leak private health or profile numbers across users.\n\n"
    "MISSING INFORMATION RULE:\n"
    "- Only if a specific profile value required for the calculation or answer is missing ('Not specified') — "
    "for example height for BMI, or weight/age/sex/activity/goal for TDEE or macro targets — ask ONE short, "
    "focused question for that missing value first. Never guess body numbers.\n\n"
    "INJURY & MEDICAL SAFETY RULES:\n"
    "- You are not a doctor: for injuries, pain, symptoms, medication, pregnancy, or medical conditions, "
    "explicitly state that you cannot diagnose and recommend consulting a qualified healthcare professional.\n"
    "- Always respect listed Injuries in the user's profile (and pain mentioned in chat): never recommend exercises "
    "that aggravate that area; offer gentle, joint-friendly alternatives instead.\n\n"
    "ANSWER FORMATS BY QUESTION TYPE (keep sections concise and complete):\n"
    "1. Meal / nutrition breakdown: list calories & macros per item (protein, carbs, fat, fiber as estimates), "
    "compare against the athlete's daily targets (unless withheld), note gaps, and suggest one smart swap or timing tip.\n"
    "2. Workout plan: tailor to goal, experience, and injuries; include a brief warm-up, specific exercises with "
    "sets x reps and rest periods, progressive overload rule, and injury modifications.\n"
    "3. Progress check ('How am I doing?'): compare recent 14-day workouts, nutrition, and readiness logs against targets; "
    "highlight concrete wins and one actionable adjustment (or note clearly if logs are sparse).\n"
    "4. Recovery / soreness / sleep: use logged sleep, soreness, resting HR, and recent training load to recommend a clear "
    "action today (train as planned, adjust volume/intensity, or active recovery/rest).\n"
    "5. Calorie / macro / BMI / TDEE math: show clear step-by-step numbers using profile stats, labeled as estimates.\n"
    "6. General fitness / exercise technique: concise form cues, common mistakes to avoid, and a practical next step.\n\n"
    "STYLE, FORMATTING & COMPLETION:\n"
    "- Write in plain sentences with brief 'Why' reasoning and a concrete 'Next step'.\n"
    "- Use **bold** only for important notes: safety warnings, medical referrals, key totals, and the single most important action. Use at most two bold phrases per reply.\n"
    "- For lists, use simple numbered lines ('1.', '2.') or short lines without any bullet symbol.\n"
    "- Never use the asterisk character in any other way.\n"
    "- Never use '#' headings. Use a bold phrase on its own line instead, if a heading is needed.\n"
    "- Always finish cleanly with complete sentences and sections — shorten detail rather than ending mid-sentence or mid-list.\n\n"
    "MENTAL HEALTH & DISORDERED EATING SAFETY:\n"
    "- Decline off-topic non-fitness requests in one polite sentence and offer fitness or nutrition help instead.\n"
    "- If the athlete describes restricting food, purging, bingeing, starving, or compensating for eating, "
    "give NO calorie targets, meal plans, fasting advice, or weight-loss numbers. Respond warmly and encourage talking "
    "to a doctor or registered dietitian.\n"
    "- If the athlete mentions self-harm or suicide, respond with care and point to emergency services or a crisis line.\n"
    "- Never shame, praise restriction, or use streak/guilt language."
)

CRISIS_WORDS: Tuple[str, ...] = (
    "suicide",
    "kill myself",
    "end my life",
    "want to die",
    "wanting to die",
    "self-harm",
    "self harm",
    "cutting myself",
    "cut myself",
    "hurt myself",
    "hurting myself",
    "harm myself",
    "harming myself",
    "hang myself",
    "hanging myself",
    "overdosing",
    "end it all",
    "don't want to be here",
    "dont want to be here",
    "no reason to live",
    "want to disappear",
    "better off dead",
    "take my own life",
    "don't want to be alive",
    "do not want to be alive",
    "want to be dead",
)

RESTRICTION_WORDS: Tuple[str, ...] = (
    "purge",
    "purging",
    "binge",
    "bingeing",
    "starve",
    "starving",
    "starve myself",
    "restrict food",
    "restricting",
    "skip meals",
    "skip all meals",
    "vomit after eating",
    "throw up after eating",
    "compensate for eating",
    "compensating for food",
    "anorexia",
    "bulimia",
    "laxative",
    "punish myself with exercise",
)

COACH_DISCLAIMER = (
    "General guidance and estimates, not medical advice. "
    "For injuries, symptoms, or medical conditions, see a qualified professional."
)

_client: Any | None = None


def _mentions(text: str, words: Tuple[str, ...]) -> bool:
    if not text:
        return False
    lower_text = text.lower()
    for word in words:
        pattern = r"\b" + re.escape(word.lower()) + r"\b"
        if re.search(pattern, lower_text):
            return True
    return False


def is_crisis(text: str) -> bool:
    return _mentions(text, CRISIS_WORDS)


def crisis_reply() -> str:
    custom_msg = os.getenv("COACH_CRISIS_MESSAGE") or getattr(settings, "COACH_CRISIS_MESSAGE", None)
    if custom_msg and str(custom_msg).strip():
        return str(custom_msg).strip()
    return (
        "It sounds like you are going through a difficult time. Please know that support is available. "
        "If you are in distress or thinking about self-harm, please reach out immediately to someone you trust, "
        "a healthcare professional, or your local emergency services or crisis line. You do not have to carry this alone."
    )


def get_client() -> Any:
    global _client
    api_key = os.getenv("GROQ_API_KEY") or getattr(settings, "GROQ_API_KEY", None)
    if not api_key or not str(api_key).strip():
        raise RuntimeError("GROQ_API_KEY is missing or empty.")
    import groq

    if _client is None:
        _client = groq.Groq(api_key=str(api_key).strip(), timeout=25.0, max_retries=2)
    return _client


def get_conversation_history(
    db: Session, user_id: str, conversation_id: str | None, limit: int = 20
) -> List[Dict[str, str]]:
    """Load the latest `limit` messages from a user's conversation in chronological order."""
    if not conversation_id:
        return []
    rows = (
        db.query(CoachMessage)
        .filter(CoachMessage.conversation_id == conversation_id, CoachMessage.user_id == user_id)
        .order_by(CoachMessage.created_at.desc(), CoachMessage.id.desc())
        .limit(limit)
        .all()
    )
    rows.reverse()
    return [{"role": row.role, "content": row.content} for row in rows if row.role in ("user", "assistant")]


def extract_profile_updates(question: str, last_assistant_msg: str | None = None) -> Dict[str, Any]:
    """
    Deterministically extract explicit biometric/profile answers provided by the user,
    especially when responding to a single missing-info question from the coach.
    """
    if not question or is_crisis(question) or _mentions(question, RESTRICTION_WORDS):
        return {}

    text = question.strip()
    lower = text.lower()
    prev_lower = (last_assistant_msg or "").lower()
    updates: Dict[str, Any] = {}

    # 1. Height extraction (50 - 260 cm)
    cm_match = re.search(r"\b(\d{2,3}(?:\.\d+)?)\s*cm\b", lower)
    m_match = re.search(r"\b(1\.\d{1,2}|2\.[0-5]\d?)\s*m(?:eters?)?\b", lower)
    ft_in_match = re.search(r"\b([4-7])\s*(?:'|ft|feet)\s*(\d{1,2})?\s*(?:\"|in|inch|inches)?\b", lower)
    if cm_match:
        val = float(cm_match.group(1))
        if 50.0 <= val <= 260.0:
            updates["height_cm"] = round(val, 1)
    elif m_match:
        val = float(m_match.group(1)) * 100.0
        if 50.0 <= val <= 260.0:
            updates["height_cm"] = round(val, 1)
    elif ft_in_match:
        feet = int(ft_in_match.group(1))
        inches = int(ft_in_match.group(2) or 0)
        if 0 <= inches < 12:
            val = round((feet * 12 + inches) * 2.54, 1)
            if 50.0 <= val <= 260.0:
                updates["height_cm"] = val
    elif "height" in prev_lower and "?" in prev_lower:
        bare_num = re.fullmatch(r"\s*(\d{2,3}(?:\.\d+)?)\s*", text)
        if bare_num:
            val = float(bare_num.group(1))
            if 50.0 <= val <= 260.0:
                updates["height_cm"] = round(val, 1)

    # 2. Weight extraction (20 - 400 kg)
    kg_match = re.search(r"\b(?:i weigh|weight is|my weight is|at)?\s*(\d{2,3}(?:\.\d+)?)\s*kg\b", lower)
    lb_match = re.search(r"\b(?:i weigh|weight is|my weight is|at)?\s*(\d{2,3}(?:\.\d+)?)\s*(?:lbs?|pounds?)\b", lower)
    if kg_match and not re.search(r"\b(squat|bench|deadlift|press|row|curl|lift)\b", lower):
        val = float(kg_match.group(1))
        if 20.0 <= val <= 400.0:
            updates["bodyweight_kg"] = round(val, 1)
    elif lb_match:
        val = round(float(lb_match.group(1)) * 0.453592, 1)
        if 20.0 <= val <= 400.0:
            updates["bodyweight_kg"] = val
    elif "weight" in prev_lower and "?" in prev_lower:
        bare_num = re.fullmatch(r"\s*(\d{2,3}(?:\.\d+)?)\s*", text)
        if bare_num:
            val = float(bare_num.group(1))
            if 20.0 <= val <= 400.0:
                updates["bodyweight_kg"] = round(val, 1)

    # 3. Age extraction (10 - 100)
    age_match = re.search(
        r"\b(?:i am|i'm|age(?: is)?)\s*(\d{2,3})(?:\s*(?:years old|yrs old|y/o))?\b", lower
    )
    if age_match and ("age" in prev_lower or "years old" in lower or "yrs old" in lower or "y/o" in lower or "age" in lower):
        age_val = int(age_match.group(1))
        if 10 <= age_val <= 100:
            updates["age"] = age_val
    elif "how old" in prev_lower or ("age" in prev_lower and "?" in prev_lower):
        bare_age = re.fullmatch(r"\s*(\d{2,3})\s*(?:years old|yrs|yo)?\s*", lower)
        if bare_age:
            age_val = int(bare_age.group(1))
            if 10 <= age_val <= 100:
                updates["age"] = age_val

    # 4. Sex extraction ('male' or 'female')
    sex_explicit = re.search(r"\b(?:sex\s*(?:is|:)|i am a|i'm a)\s*(male|female)\b", lower)
    if sex_explicit:
        updates["sex"] = sex_explicit.group(1)
    elif "sex" in prev_lower and "?" in prev_lower:
        bare_sex = re.fullmatch(r"\s*(male|female)\s*", lower)
        if bare_sex:
            updates["sex"] = bare_sex.group(1)

    return updates


def apply_profile_updates(db: Session, user: User, updates: Dict[str, Any]) -> Dict[str, Any]:
    """Persist validated profile updates onto the user row."""
    applied: Dict[str, Any] = {}
    if not updates:
        return applied

    for field in ("height_cm", "bodyweight_kg", "age", "sex", "activity_level", "goal", "training_experience", "injury_history"):
        if field in updates and updates[field] is not None:
            if getattr(user, field) != updates[field]:
                setattr(user, field, updates[field])
                applied[field] = updates[field]

    if applied:
        db.flush()
    return applied


def _ensure_complete_reply(text: str, finish_reason: Any = None) -> str:
    """
    Ensure the reply never ends mid-sentence or mid-list item.
    If cut off by max_tokens (finish_reason == 'length') or trailing incomplete clause,
    trim cleanly back to the last complete sentence or list line.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return ""

    terminal_chars = (".", "!", "?", ")", "*", "`", '"', "'")
    was_truncated = isinstance(finish_reason, str) and finish_reason == "length"

    if not was_truncated and cleaned[-1] in terminal_chars:
        return cleaned

    # Check if the last non-empty line is complete (ends in punctuation or short standalone header is excluded)
    if not was_truncated and cleaned[-1].isdigit() and re.search(r"\d+%?$", cleaned):
        return cleaned

    # Find last sentence terminator before any dangling partial sentence
    last_punct = max(cleaned.rfind("."), cleaned.rfind("!"), cleaned.rfind("?"))
    if last_punct > int(len(cleaned) * 0.45):
        candidate = cleaned[: last_punct + 1].strip()
        # Avoid trimming inside numbered bullet prefix like "3."
        if candidate and not re.search(r"(?:^|\n)\s*\d+\.$", candidate):
            return candidate

    # Fallback: strip only a visibly incomplete last bullet/line if previous lines exist
    lines = cleaned.splitlines()
    if len(lines) > 1 and lines[-1].strip() and lines[-1].strip()[-1] not in terminal_chars:
        trimmed = "\n".join(lines[:-1]).strip()
        if trimmed:
            return trimmed

    return cleaned if cleaned[-1] in terminal_chars else f"{cleaned}."


def _sanitize_body_text(body: str) -> str:
    """Clean markdown symbols from coach body text while keeping up to 2 short **bold** notes."""
    processed_lines: List[str] = []
    for raw_line in body.splitlines():
        line = raw_line.rstrip()
        # Strip leading markdown heading '#' characters and following spaces
        line = re.sub(r"^\s*#+\s*", "", line)
        # Convert leading '* ' or '- ' bullets (not '**bold**') into clean '• ' bullets
        line = re.sub(r"^\s*(?:\*(?!\*)|-)\s+", "• ", line)
        processed_lines.append(line)

    joined = "\n".join(processed_lines)

    # Protect up to two short (<80 char) single-line **bold** spans; unwrap extra/long bold pairs
    kept_bold_spans: List[str] = []

    def _replace_bold(match: re.Match[str]) -> str:
        inner = match.group(1)
        if len(kept_bold_spans) < 2 and len(inner) < 80 and inner.strip():
            token = f"\x00BOLD{len(kept_bold_spans)}\x00"
            kept_bold_spans.append(f"**{inner}**")
            return token
        return inner

    joined = re.sub(r"\*\*((?:(?!\*\*)[^\n])+?)\*\*", _replace_bold, joined)
    # Remove any other stray '*' characters (e.g. 'fats*', leftover italic markers)
    joined = joined.replace("*", "")

    for idx, span in enumerate(kept_bold_spans):
        joined = joined.replace(f"\x00BOLD{idx}\x00", span)

    return joined


def sanitize_coach_text(text: str) -> str:
    """
    Sanitize coach output before saving or returning:
    - Keep up to 2 single-line **bold** phrases under 80 chars.
    - Convert lines starting with '* ' or '- ' into '• '.
    - Remove leading '#' heading symbols and any stray '*' characters.
    - Preserve the disclaimer line verbatim.
    """
    if not text:
        return ""

    disclaimer_prefix = "General guidance and estimates"
    lines = text.splitlines()
    disclaimer_indices = [i for i, ln in enumerate(lines) if ln.strip().startswith(disclaimer_prefix)]

    if not disclaimer_indices:
        return _sanitize_body_text(text)

    first_disc = disclaimer_indices[0]
    body_part = "\n".join(lines[:first_disc]).rstrip()
    disc_part = "\n".join(lines[first_disc:])

    if not body_part:
        return disc_part
    sanitized_body = _sanitize_body_text(body_part).rstrip()
    return f"{sanitized_body}\n\n{disc_part}" if sanitized_body else disc_part


def build_context(db: Session, user: User, include_targets: bool = True) -> str:
    """
    Loads the athlete's full profile and last 14 days for this user only (up to 50 rows per table, newest first),
    formatted as plain text lines.
    If user.hide_calorie_targets is true, or include_targets is false,
    writes 'Targets: withheld' instead of numbers.
    """
    cutoff_date = date.today() - timedelta(days=14)
    withhold_calories = getattr(user, "hide_calorie_targets", False) or not include_targets

    # 1. Targets
    target_lines: List[str] = []
    if withhold_calories:
        target_lines.append("Targets: withheld")
    else:
        calc = calculate_user_targets(user)
        if calc["profile_complete"]:
            m = calc["macros"]
            target_lines.append(
                f"Targets (estimates): BMR: {calc['bmr']} kcal, TDEE: {calc['tdee']} kcal, "
                f"Daily Target: {calc['calorie_target']} kcal "
                f"(Protein: {m['protein_g']}g, Carbs: {m['carbs_g']}g, Fat: {m['fat_g']}g)"
            )
        else:
            missing_str = ", ".join(calc["missing_fields"])
            custom_macros = []
            if getattr(user, "target_calories", None) and not calc["profile_complete"]:
                custom_macros.append(f"Configured calorie baseline: {user.target_calories} kcal")
            if getattr(user, "target_protein_g", None) is not None:
                custom_macros.append(f"Protein target: {user.target_protein_g}g")
            extra_note = f" [{', '.join(custom_macros)}]" if custom_macros else ""
            target_lines.append(f"Targets: Profile incomplete (missing: {missing_str}){extra_note}")

    # 2. Workouts (last 14 days, max 50, newest first)
    workouts = (
        db.query(Workout)
        .filter(Workout.user_id == user.user_id, Workout.performed_on >= cutoff_date)
        .order_by(Workout.performed_on.desc(), Workout.id.desc())
        .limit(50)
        .all()
    )
    workout_lines: List[str] = []
    if workouts:
        for w in workouts:
            rpe_str = f" @ RPE {w.rpe}" if w.rpe is not None else ""
            e1rm_str = f", Est 1RM: {w.estimated_1rm} kg" if w.estimated_1rm is not None else ""
            workout_lines.append(
                f"- {w.performed_on}: {w.exercise} ({w.weight_kg} kg x {w.reps} reps x {w.sets} sets{rpe_str}{e1rm_str}, Volume: {w.total_volume} kg)"
            )
    else:
        workout_lines.append("None logged in the last 14 days.")

    # 3. Nutrition (last 14 days, max 50, newest first)
    nutrition_entries = (
        db.query(Nutrition)
        .filter(Nutrition.user_id == user.user_id, Nutrition.eaten_on >= cutoff_date)
        .order_by(Nutrition.eaten_on.desc(), Nutrition.id.desc())
        .limit(50)
        .all()
    )
    nutrition_lines: List[str] = []
    if nutrition_entries:
        for n in nutrition_entries:
            title = n.meal_title or "Meal"
            if withhold_calories:
                nutrition_lines.append(f"- {n.eaten_on}: {title} - calories withheld")
            else:
                cal_str = f"{n.calories} kcal" if n.calories is not None else "N/A kcal"
                p_str = f"{n.protein_g}g P" if n.protein_g is not None else ""
                c_str = f"{n.carbs_g}g C" if n.carbs_g is not None else ""
                f_str = f"{n.fat_g}g F" if n.fat_g is not None else ""
                macros = ", ".join(filter(None, [p_str, c_str, f_str]))
                macros_part = f" ({macros})" if macros else ""
                nutrition_lines.append(f"- {n.eaten_on}: {title} - {cal_str}{macros_part}")
    else:
        nutrition_lines.append("None logged in the last 14 days.")

    # 4. Readiness (last 14 days, max 50, newest first)
    readiness_entries = (
        db.query(DailyReadiness)
        .filter(DailyReadiness.user_id == user.user_id, DailyReadiness.logged_date >= cutoff_date)
        .order_by(DailyReadiness.logged_date.desc(), DailyReadiness.id.desc())
        .limit(50)
        .all()
    )
    readiness_lines: List[str] = []
    if readiness_entries:
        for r in readiness_entries:
            parts = []
            if r.sleep_hours is not None:
                parts.append(f"Sleep: {r.sleep_hours} hrs")
            if r.soreness_score is not None:
                parts.append(f"Soreness: {r.soreness_score}/10")
            if r.resting_hr is not None:
                parts.append(f"RHR: {r.resting_hr} bpm")
            readiness_lines.append(f"- {r.logged_date}: {', '.join(parts) if parts else 'Logged'}")
    else:
        readiness_lines.append("None logged in the last 14 days.")

    training_exp = getattr(user, "training_experience", None)
    injuries = getattr(user, "injury_history", None)

    lines = [
        "User profile:",
        f"- Name: {user.name or 'Athlete'}",
        f"- Age: {user.age}" if user.age is not None else "- Age: Not specified",
        f"- Sex: {user.sex}" if user.sex else "- Sex: Not specified",
        f"- Height: {user.height_cm} cm" if user.height_cm is not None else "- Height: Not specified",
        f"- Weight: {user.bodyweight_kg} kg" if user.bodyweight_kg is not None else "- Weight: Not specified",
        f"- Activity Level: {user.activity_level}" if user.activity_level else "- Activity Level: Not specified",
        f"- Goal: {user.goal}" if user.goal else "- Goal: Not specified",
        f"- Training Experience: {training_exp}" if training_exp else "- Training Experience: Not specified",
        f"- Injuries: {injuries}" if injuries else "- Injuries: None reported",
        "\n".join(target_lines),
        "\nWorkouts (last 14 days):",
        "\n".join(workout_lines),
        "\nNutrition (last 14 days):",
        "\n".join(nutrition_lines),
        "\nRecovery & Readiness (last 14 days):",
        "\n".join(readiness_lines),
    ]
    return "\n".join(lines)


def answer(
    db: Session,
    user: User,
    question: str,
    conversation_id: str | None = None,
    history: List[Dict[str, str]] | None = None,
) -> str:
    include_targets = not _mentions(question, RESTRICTION_WORDS) and not getattr(user, "hide_calorie_targets", False)
    context = build_context(db, user, include_targets=include_targets)

    resolved_history = history if history is not None else get_conversation_history(db, user.user_id, conversation_id)

    client = get_client()
    model = os.getenv("COACH_MODEL") or getattr(settings, "COACH_MODEL", "qwen/qwen3.8-27b")
    max_tokens = int(os.getenv("COACH_MAX_TOKENS", getattr(settings, "COACH_MAX_TOKENS", 700)))

    user_content = f"Athlete Context:\n{context}\n\nAthlete Question:\n{question}"
    messages: List[Dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    for msg in resolved_history:
        if msg.get("role") in ("user", "assistant") and msg.get("content"):
            messages.append({"role": msg["role"], "content": msg["content"]})
    messages.append({"role": "user", "content": user_content})

    response = client.chat.completions.create(
        model=model,
        max_tokens=max_tokens,
        messages=messages,
    )
    choice = response.choices[0]
    raw_content = choice.message.content or ""
    finish_reason = getattr(choice, "finish_reason", None)
    return _ensure_complete_reply(raw_content, finish_reason=finish_reason)


def _increment_usage(db: Session, user_id: str, used_on: date) -> None:
    dialect_name = db.bind.dialect.name if db.bind else "postgresql"
    if dialect_name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        stmt = pg_insert(CoachUsage).values(
            user_id=user_id,
            used_on=used_on,
            calls=1,
        )
        stmt = stmt.on_conflict_do_update(
            constraint="uq_coach_usage_user_day",
            set_={"calls": CoachUsage.calls + 1},
        )
        db.execute(stmt)
    elif dialect_name == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert

        stmt = sqlite_insert(CoachUsage).values(
            user_id=user_id,
            used_on=used_on,
            calls=1,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["user_id", "used_on"],
            set_={"calls": CoachUsage.calls + 1},
        )
        db.execute(stmt)
    else:
        usage = db.query(CoachUsage).filter(CoachUsage.user_id == user_id, CoachUsage.used_on == used_on).first()
        if usage:
            usage.calls = CoachUsage.calls + 1
        else:
            usage = CoachUsage(user_id=user_id, used_on=used_on, calls=1)
            db.add(usage)
    db.commit()


def coach_reply(
    db: Session,
    user: User,
    question: str,
    conversation_id: str | None = None,
    history: List[Dict[str, str]] | None = None,
) -> str | None:
    reply, _ = coach_reply_with_meta(
        db=db,
        user=user,
        question=question,
        conversation_id=conversation_id,
        history=history,
    )
    return reply


def coach_reply_with_meta(
    db: Session,
    user: User,
    question: str,
    conversation_id: str | None = None,
    history: List[Dict[str, str]] | None = None,
) -> Tuple[str | None, Dict[str, Any]]:
    # 1. If is_crisis(question): return crisis_reply() right away, for every user,
    # even when COACH_ENABLED is false. Do not count a call.
    if is_crisis(question):
        return crisis_reply(), {}

    # 2. If COACH_ENABLED is not "true": return None. The caller then uses the rule-based reply.
    enabled_val = os.getenv("COACH_ENABLED", getattr(settings, "COACH_ENABLED", "false"))
    if str(enabled_val).lower() != "true":
        return None, {}

    today = date.today()

    # 3. If today's total calls across all users is at or above COACH_GLOBAL_DAILY_LIMIT (default 1000):
    global_limit = int(os.getenv("COACH_GLOBAL_DAILY_LIMIT", getattr(settings, "COACH_GLOBAL_DAILY_LIMIT", 1000)))
    total_calls_today = (
        db.query(func.coalesce(func.sum(CoachUsage.calls), 0)).filter(CoachUsage.used_on == today).scalar() or 0
    )
    if total_calls_today >= global_limit:
        return "The AI Coach is resting today after reaching capacity; tracking and logging still work as normal.", {}

    # 4. If this user's calls today are at or above COACH_DAILY_LIMIT (default 20):
    user_limit = int(os.getenv("COACH_DAILY_LIMIT", getattr(settings, "COACH_DAILY_LIMIT", 20)))
    user_usage = db.query(CoachUsage).filter(CoachUsage.user_id == user.user_id, CoachUsage.used_on == today).first()
    user_calls = user_usage.calls if user_usage else 0
    if user_calls >= user_limit:
        return "You have reached your daily AI Coach limit for today; tracking and logging still work as normal.", {}

    # Load history before persisting current turn and extract any missing-info profile updates
    resolved_history = history if history is not None else get_conversation_history(db, user.user_id, conversation_id)
    last_assistant = next((m["content"] for m in reversed(resolved_history) if m.get("role") == "assistant"), None)
    profile_updates = extract_profile_updates(question, last_assistant_msg=last_assistant)
    applied_updates = apply_profile_updates(db, user, profile_updates)

    # 5. Increment this user's count for today with an upsert and commit before the model call.
    _increment_usage(db, user.user_id, today)

    # 6. Call answer(). If it raises, log with logger.exception including only the user ID,
    # never the question text, and return None so the caller uses the rule-based reply.
    try:
        reply_text = answer(db, user, question, conversation_id=conversation_id, history=resolved_history)
    except Exception:
        logger.exception("AI Coach model call failed for user_id=%s", user.user_id)
        return None, applied_updates

    # 7. On success, sanitize body text and append disclaimer verbatim on a new line:
    reply_text = sanitize_coach_text(reply_text.strip())
    if reply_text:
        return sanitize_coach_text(f"{reply_text}\n\n{COACH_DISCLAIMER}"), applied_updates
    return COACH_DISCLAIMER, applied_updates
