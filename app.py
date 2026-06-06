import datetime
import json
import logging
import os
import random
import re
import string
from collections import defaultdict
from difflib import SequenceMatcher

from sqlalchemy import DateTime, Text, create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

try:
    import google.genai as genai
except ImportError:
    genai = None


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def clean_text(text: str) -> str:
    return text.lower().translate(str.maketrans("", "", string.punctuation)).strip()


def normalize_arabic_text(text: str) -> str:
    normalized = text.strip().lower()
    replacements = {
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ة": "ه",
        "ى": "ي",
        "ؤ": "و",
        "ئ": "ي",
    }
    for source, target in replacements.items():
        normalized = normalized.replace(source, target)

    conversational_prefixes = [
        "طب لو ",
        "طب ",
        "يعني ",
        "ولو ",
        "لو ",
        "طيب ",
        "معلش ",
        "بس ",
    ]
    for prefix in conversational_prefixes:
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix):].strip()

    return normalized


def normalize_user_text(text: str) -> str:
    normalized = normalize_arabic_text(text)
    extra_replacements = {
        "تكيف": "تكييف",
        "التكيف": "التكييف",
        "الدوريه": "الدورية",
        "الصيانات": "الصيانة",
        "غرفه": "غرفة",
    }
    for source, target in extra_replacements.items():
        normalized = normalized.replace(source, target)
    return normalized


BASE_DIR = os.path.dirname(os.path.abspath(__file__))

if load_dotenv is not None:
    load_dotenv(os.path.join(BASE_DIR, ".env"))
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{os.path.join(BASE_DIR, 'memory.db')}")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-1.5-flash").strip()
MISSED_QUESTIONS_FILE = os.getenv("MISSED_QUESTIONS_FILE", os.path.join(BASE_DIR, "missed_questions.txt"))
LEARNED_ANSWERS_FILE = os.getenv("LEARNED_ANSWERS_FILE", os.path.join(BASE_DIR, "learned_answers.json"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

with open(os.path.join(BASE_DIR, "intents.json"), "r", encoding="utf-8") as f:
    intents_data = json.load(f)["intents"]


def sort_intents(intents):
    priority_order = [
        "greeting",
        "thanks",
        "goodbye",
        "buy_ac",
        "no_budget",
        "confirm_yes",
        "room_size",
        "start_diagnosis",
        "not_cooling",
        "no_air",
        "air_not_cold",
        "noise_yes",
        "whistling",
        "buzzing",
        "cracking",
        "leak",
        "bad_smell",
        "fan_problem",
        "remote_problem",
        "ac_cleaning_advices",
        "best_ac_brands_egypt",
        "inverter_vs_normal",
        "best_time_buy_ac",
        "room_size_description",
        "sunny_exposure",
        "installation_cost",
        "installation_service",
        "installation_steps",
        "ac_location",
        "need_technician_install",
        "filter_cleaning",
        "compressor_problem",
        "thermostat_problem",
        "maintenance_schedule",
        "power_issue",
        "lg_ac",
        "sharp_ac",
        "carrier_ac",
        "tornado_ac",
        "fresh_ac",
        "midea_ac",
        "room_capacity_help",
        "maintenance_schedule_help",
        "fallback",
    ]
    priority_lookup = {tag: index for index, tag in enumerate(priority_order)}
    return sorted(intents, key=lambda intent: priority_lookup.get(intent.get("tag"), len(priority_order)))


intents_data = sort_intents(intents_data)
context_state = {}
conversation_languages = {}

if GEMINI_API_KEY and genai is not None:
    genai.configure(api_key=GEMINI_API_KEY)


def detect_language(text: str) -> str:
    arabic_pattern = re.compile(r"[\u0600-\u06FF]")
    return "ar" if arabic_pattern.search(text) else "en"


def resolve_language(user_input: str, user_id: str = "guest") -> str:
    arabic_pattern = re.compile(r"[\u0600-\u06FF]")
    english_pattern = re.compile(r"[A-Za-z]")
    previous_language = conversation_languages.get(user_id)

    if arabic_pattern.search(user_input):
        conversation_languages[user_id] = "ar"
        return "ar"

    if english_pattern.search(user_input):
        conversation_languages[user_id] = "en"
        return "en"

    if previous_language:
        return previous_language

    detected_language = detect_language(user_input)
    conversation_languages[user_id] = detected_language
    return detected_language


def build_budget_response(budget: int, lang: str) -> str:
    if budget <= 20000:
        options = ["Tornado 1.5 HP", "Fresh 1.5 HP"]
    elif budget <= 30000:
        options = ["Sharp 1.5 HP", "Midea 1.5 HP Inverter", "Fresh 2 HP Inverter"]
    elif budget <= 40000:
        options = ["LG Inverter", "Sharp Digital", "Fresh Inverter"]
    else:
        options = ["Carrier Premium", "LG Dual Inverter", "Sharp Plasmacluster Inverter"]

    options_text = "\n".join(f"- {option}" for option in options)
    if lang == "ar":
        return (
            f"بناءً على ميزانية {budget:,} جنيه، دي اختيارات مناسبة:\n"
            f"{options_text}\n"
            "تحب أساعدك تختار الأفضل حسب مساحة الغرفة؟"
        )

    return (
        f"Based on a {budget:,} EGP budget, here are suitable options:\n"
        f"{options_text}\n"
        "Do you want help choosing the best one based on your room size?"
    )


def get_capacity_by_area(area: float) -> str:
    if area <= 12:
        return "1.5 HP"
    if area <= 18:
        return "2.25 HP"
    if area <= 24:
        return "3 HP"
    if area <= 32:
        return "4 HP"
    if area <= 40:
        return "5 HP"
    return "more than 5 HP or multiple AC units"


def get_large_room_note(lang: str) -> str:
    responses = {
        "en": "This is a very large room, so you may need more than one AC unit or a commercial-sized system.",
        "ar": "دي مساحة كبيرة جدًا، وممكن تحتاج أكتر من تكييف أو نظام أكبر من المنزلي العادي.",
    }
    return responses[lang]


def get_room_clarification_response(lang: str) -> str:
    responses = {
        "en": "Please send the room dimensions like 4x5 meters, or tell me the area in square meters so I can choose the right AC capacity.",
        "ar": "قولّي مقاس الغرفة مثل 4x5 متر، أو ابعت المساحة بالمتر المربع عشان أحدد القدرة المناسبة.",
    }
    return responses[lang]


def parse_room_size(message: str, assume_area: bool = False):
    normalized_message = message.lower().replace("×", "x")
    dimension_match = re.search(r"(\d+)\s*(?:x|\*|by)\s*(\d+)", normalized_message)
    if dimension_match:
        width = int(dimension_match.group(1))
        height = int(dimension_match.group(2))
        return {
            "kind": "dimensions",
            "width": width,
            "height": height,
            "area": width * height,
        }

    numbers = [int(number) for number in re.findall(r"\d+", normalized_message)]
    area_keywords = [
        "sqm",
        "sq m",
        "square meter",
        "square meters",
        "meter",
        "meters",
        "m2",
        "متر",
        "متر مربع",
        "مساحة",
    ]
    if len(numbers) == 1 and (assume_area or any(keyword in normalized_message for keyword in area_keywords)):
        return {"kind": "area", "area": numbers[0]}

    return None


def split_compound_message(message: str):
    separators_pattern = (
        r"(?:\s+(?:and|also|plus|then|with|as well as)\s+|"
        r"\s*[,;؟?]+\s*|"
        r"\s+و\s+|"
        r"\s+وكمان\s+|"
        r"\s+كمان\s+)"
    )
    parts = [part.strip() for part in re.split(separators_pattern, message, flags=re.IGNORECASE) if part and part.strip()]
    return parts if len(parts) > 1 else [message.strip()]


def get_noise_summary_response(lang: str) -> str:
    responses = {
        "en": (
            "If you mean all three sounds:\n"
            "- Whistling usually means a dirty filter or an air leak.\n"
            "- Buzzing may point to an electrical issue.\n"
            "- Cracking is sometimes normal because of temperature changes.\n"
            "If more than one sound happens together, clean the filter first and ask a technician to inspect the unit."
        ),
        "ar": (
            "لو تقصد كلهم:\n"
            "- الصفير غالبًا معناه فلتر محتاج تنظيف أو تسريب هوا.\n"
            "- الزن ممكن يدل على مشكلة كهرباء.\n"
            "- الفرقعة أحيانًا بتكون طبيعية بسبب تغير الحرارة.\n"
            "ولو في أكتر من صوت مع بعض، الأفضل تبدأ بتنظيف الفلتر ولو استمرت المشكلة تكلم فني."
        ),
    }
    return responses[lang]


def ask_ai_fallback(user_input: str, lang: str):
    if not GEMINI_API_KEY or genai is None:
        return None

    system_prompt = (
        "You are an AC assistant for air-conditioner topics only. "
        "Answer only questions related to AC buying, installation, maintenance, cleaning, diagnostics, electricity use, parts, and brands. "
        "If the user asks something unrelated to air conditioners, politely say you can only help with AC topics. "
        "Keep the answer short, helpful, and practical. "
        f"Respond in {'Arabic' if lang == 'ar' else 'English'}."
    )

    try:
        model = genai.GenerativeModel(GEMINI_MODEL)
        response = model.generate_content(
            [
                {"role": "user", "parts": [system_prompt]},
                {"role": "user", "parts": [user_input]},
            ]
        )
        text = getattr(response, "text", "") or ""
        cleaned_text = text.strip()
        return cleaned_text or None
    except Exception as exc:
        logging.error("AI fallback failed: %s", exc)
        return None


def log_missed_question(user_input: str, lang: str, user_id: str):
    try:
        timestamp = datetime.datetime.utcnow().isoformat()
        with open(MISSED_QUESTIONS_FILE, "a", encoding="utf-8") as file:
            file.write(f"{timestamp}\t{user_id}\t{lang}\t{user_input}\n")
    except Exception as exc:
        logging.error("Failed to log missed question: %s", exc)


def read_missed_questions():
    if not os.path.exists(MISSED_QUESTIONS_FILE):
        return []

    missed_questions = []
    with open(MISSED_QUESTIONS_FILE, "r", encoding="utf-8") as file:
        for index, line in enumerate(file, start=1):
            row = line.rstrip("\n")
            if not row.strip():
                continue

            parts = row.split("\t", 3)
            if len(parts) != 4:
                missed_questions.append({
                    "id": index,
                    "timestamp": None,
                    "user_id": None,
                    "language": None,
                    "question": row,
                })
                continue

            timestamp, user_id, lang, question = parts
            missed_questions.append({
                "id": index,
                "timestamp": timestamp,
                "user_id": user_id,
                "language": lang,
                "question": question,
            })

    return missed_questions


def normalize_question_for_lookup(question: str) -> str:
    return clean_text(normalize_user_text(question))


def load_learned_answers():
    if not os.path.exists(LEARNED_ANSWERS_FILE):
        return []

    try:
        with open(LEARNED_ANSWERS_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (json.JSONDecodeError, OSError) as exc:
        logging.error("Failed to load learned answers: %s", exc)
        return []

    if not isinstance(data, list):
        return []

    return data


def save_learned_answers(answers):
    with open(LEARNED_ANSWERS_FILE, "w", encoding="utf-8") as file:
        json.dump(answers, file, ensure_ascii=False, indent=4)


def remove_missed_question(question: str):
    if not os.path.exists(MISSED_QUESTIONS_FILE):
        return

    question_key = normalize_question_for_lookup(question)
    kept_lines = []

    with open(MISSED_QUESTIONS_FILE, "r", encoding="utf-8") as file:
        for line in file:
            row = line.rstrip("\n")
            parts = row.split("\t", 3)
            saved_question = parts[3] if len(parts) == 4 else row
            if normalize_question_for_lookup(saved_question) != question_key:
                kept_lines.append(line)

    with open(MISSED_QUESTIONS_FILE, "w", encoding="utf-8") as file:
        file.writelines(kept_lines)


def find_learned_answer(user_input: str, lang: str):
    input_key = normalize_question_for_lookup(user_input)
    best_answer = None
    best_score = 0

    for item in load_learned_answers():
        question = str(item.get("question", ""))
        answer = str(item.get("answer", ""))
        answer_lang = str(item.get("language", "")).lower()

        if not question or not answer:
            continue

        if answer_lang and answer_lang != lang:
            continue

        question_key = normalize_question_for_lookup(question)
        if not question_key:
            continue

        score = similarity(input_key, question_key)
        if input_key == question_key:
            score = 1

        if score > best_score:
            best_score = score
            best_answer = answer

    return best_answer if best_score >= 0.78 else None


def add_answer_for_missed_question(question: str, answer: str, lang: str):
    global intents_data

    lang = lang if lang in {"en", "ar"} else detect_language(question)
    intents_path = os.path.join(BASE_DIR, "intents.json")
    question_key = normalize_question_for_lookup(question)

    learned_answers = load_learned_answers()
    updated_existing_answer = False
    for item in learned_answers:
        if normalize_question_for_lookup(str(item.get("question", ""))) == question_key:
            item["question"] = question
            item["answer"] = answer
            item["language"] = lang
            item["updated_at"] = datetime.datetime.utcnow().isoformat()
            updated_existing_answer = True
            break

    if not updated_existing_answer:
        learned_answers.append({
            "question": question,
            "answer": answer,
            "language": lang,
            "created_at": datetime.datetime.utcnow().isoformat(),
        })

    save_learned_answers(learned_answers)
    remove_missed_question(question)

    with open(intents_path, "r", encoding="utf-8") as file:
        data = json.load(file)

    timestamp = datetime.datetime.utcnow().strftime("%Y%m%d%H%M%S")
    learned_intent = {
        "tag": f"learned_{timestamp}",
        "patterns": {
            "en": [question] if lang == "en" else [],
            "ar": [question] if lang == "ar" else [],
        },
        "responses": {
            "en": [answer],
            "ar": [answer],
        },
    }

    data.setdefault("intents", []).append(learned_intent)

    with open(intents_path, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=4)

    intents_data = sort_intents(data["intents"])
    return learned_intent


def is_reset_command(user_input: str) -> bool:
    normalized_text = clean_text(normalize_arabic_text(user_input))
    reset_commands = {
        "reset",
        "new chat",
        "start over",
        "restart",
        "clear chat",
        "ابدأ من جديد",
        "ابدا من جديد",
        "ابدأ جديد",
        "اعمل ريست",
        "ريست",
        "امسح المحادثه",
        "امسح المحادثة",
        "محادثه جديده",
        "محادثة جديدة",
        "ابدأ محادثه جديده",
        "ابدأ محادثة جديدة",
    }
    return normalized_text in reset_commands


def match_intent(user_input: str, lang: str, user_id: str = "guest"):
    user_input_clean = clean_text(normalize_arabic_text(user_input))
    logging.info("Matching intent for: %s", user_input)

    current_context = context_state.get(user_id)
    numeric_values = [int(number) for number in re.findall(r"\d+", user_input)]

    if current_context == "asking_budget" and len(numeric_values) == 1:
        return build_budget_response(numeric_values[0], lang)

    if current_context == "asking_room":
        if parse_room_size(user_input) is not None:
            return None
        vague_room_phrases = {
            "ar": ["صغيره", "صغيرة", "مش كبيرة", "كبيره", "كبيرة", "متوسطة", "واسعة"],
            "en": ["small room", "small", "not big", "medium room", "medium", "big room", "large room", "large"],
        }
        if any(phrase in user_input_clean for phrase in vague_room_phrases.get(lang, [])):
            return get_room_clarification_response(lang)

    context_shortcuts = {
        "step1": {
            "ar": {"لا": "not_cooling", "مش بيبرد": "not_cooling"},
            "en": {"no": "not_cooling", "not cooling": "not_cooling"},
        },
        "step2": {
            "ar": {"لا": "no_air", "مفيش": "no_air"},
            "en": {"no": "no_air", "no air": "no_air"},
        },
        "noise_check": {
            "ar": {"ايوه": "noise_yes", "في صوت": "noise_yes"},
            "en": {"yes": "noise_yes", "there is noise": "noise_yes"},
        },
    }

    if current_context == "noise_type":
        all_sounds_phrases = {
            "ar": ["التلاته", "كلهم", "كل التلاته", "الثلاثه", "كل الثلاثه"],
            "en": ["all three", "all of them", "all sounds", "the three of them"],
        }
        if any(phrase in user_input_clean for phrase in all_sounds_phrases.get(lang, [])):
            return get_noise_summary_response(lang)

    shortcuts_for_context = context_shortcuts.get(current_context, {}).get(lang, {})
    for shortcut, target_tag in shortcuts_for_context.items():
        if shortcut in user_input_clean:
            for intent in intents_data:
                if intent.get("tag") == target_tag:
                    if "context_set" in intent:
                        context_state[user_id] = intent["context_set"]
                    return random.choice(intent["responses"][lang])

    for intent in intents_data:
        if intent.get("context_filter") != current_context:
            continue
        patterns = intent.get("patterns", {}).get(lang, [])
        for pattern in patterns:
            pattern_clean = clean_text(normalize_user_text(pattern))
            if pattern_clean and pattern_clean in user_input_clean:
                if "context_set" in intent:
                    context_state[user_id] = intent["context_set"]
                return random.choice(intent["responses"][lang])
            if similarity(user_input_clean, pattern_clean) >= 0.6:
                if "context_set" in intent:
                    context_state[user_id] = intent["context_set"]
                return random.choice(intent["responses"][lang])

    keywords_map = {
        "not_cooling": ["not cooling", "no cold", "weak", "مش بيبرد", "ضعيف"],
        "no_air": ["no air", "not blowing", "weak air", "مفيش هوا", "مش بيطلع هوا"],
        "bad_smell": ["bad smell", "odor", "smell", "ريحة", "ريحة وحشة"],
        "fan_problem": ["fan", "fan not working", "مروحة", "المروحة مش شغالة"],
        "leak": ["water", "leak", "ice", "مية", "تلج", "بينزل مية"],
    }

    for tag, words in keywords_map.items():
        if any(word in user_input_clean for word in words):
            for intent in intents_data:
                if intent.get("tag") == tag:
                    return random.choice(intent["responses"].get(lang, intent["responses"]["en"]))

    for intent in intents_data:
        patterns = intent.get("patterns", {}).get(lang, [])
        normalized_patterns = [clean_text(normalize_arabic_text(pattern)) for pattern in patterns]
        if user_input_clean in normalized_patterns:
            if "context_set" in intent:
                context_state[user_id] = intent["context_set"]
            return random.choice(intent["responses"][lang])

    if current_context is None:
        diagnosis_keywords = ["تكييف", "التكييف", "تبريد", "بيبرد", "هوا", "بارد", "cold", "cooling", "airflow"]
        if any(keyword in user_input_clean for keyword in diagnosis_keywords):
            for intent in intents_data:
                if intent.get("tag") == "start_diagnosis":
                    if "context_set" in intent:
                        context_state[user_id] = intent["context_set"]
                    return random.choice(intent["responses"][lang])

    if current_context == "asking_room":
        return get_room_clarification_response(lang)

    best_match = None
    highest_score = 0.0

    for intent in intents_data:
        if intent.get("tag") == "fallback":
            continue
        patterns = intent.get("patterns", {}).get(lang, [])
        for pattern in patterns:
            pattern_clean = clean_text(normalize_user_text(pattern))
            score = similarity(user_input_clean, pattern_clean)
            if score > highest_score:
                highest_score = score
                best_match = intent

    if best_match and highest_score >= 0.7:
        if "context_set" in best_match:
            context_state[user_id] = best_match["context_set"]
        return random.choice(best_match["responses"][lang])

    return None


def recommend_ac(message: str, lang: str):
    message_lower = message.lower()
    numbers = [int(number) for number in re.findall(r"\d+", message)]

    if "no budget" in message_lower or "not sure" in message_lower or "مش عارف" in message_lower:
        return {
            "en": "LG Inverter is a strong all-around choice if you want efficiency, quiet operation, and reliable cooling.",
            "ar": "تكييف LG إنفرتر اختيار قوي لو عايز كفاءة أعلى وهدوء وتبريد ثابت.",
        }[lang]

    room_size = parse_room_size(message)
    if room_size:
        hp = get_capacity_by_area(room_size["area"])
        sunny = any(word in message_lower for word in ["sun", "sunny", "شمس", "مشمس"])
        if sunny:
            hp = f"slightly above {hp}"

        if room_size["kind"] == "dimensions":
            room_label_en = f"{room_size['width']} x {room_size['height']}"
            room_label_ar = f"{room_size['width']} × {room_size['height']}"
        else:
            room_label_en = f"{room_size['area']} square meters"
            room_label_ar = f"{room_size['area']} متر مربع"

        return {
            "en": f"For a room size of {room_label_en}, look for around {hp}. If the room gets strong sun, go a bit higher in capacity.",
            "ar": f"لمساحة {room_label_ar} غالبًا تحتاج حوالي {hp}. ولو الغرفة مشمسة اختار قدرة أعلى شوية.",
        }[lang]

    if len(numbers) == 1:
        budget = numbers[0]
        if budget <= 20000:
            return {
                "en": "Tornado or Fresh are the best budget-friendly options in this range.",
                "ar": "تورنيدو أو فريش من أفضل الخيارات الاقتصادية في الفئة دي.",
            }[lang]
        if budget <= 30000:
            return {
                "en": "Sharp or Midea are solid mid-range choices with good value.",
                "ar": "شارب أو ميديا خيارات متوسطة ممتازة مقابل السعر.",
            }[lang]
        if budget <= 40000:
            return {
                "en": "LG Inverter is a very strong option in this budget range.",
                "ar": "LG إنفرتر من أقوى الاختيارات في الفئة السعرية دي.",
            }[lang]
        return {
            "en": "Carrier is a strong premium option if you want top-tier performance.",
            "ar": "كاريير اختيار ممتاز لو عايز فئة أعلى وأداء قوي.",
        }[lang]

    return None


def get_room_clarification_response(lang: str) -> str:
    responses = {
        "en": "Please send the room dimensions like 4x5 meters, or tell me the area in square meters so I can choose the right AC capacity.",
        "ar": "قولي مقاس الغرفة مثل 4x5 متر، أو ابعتي المساحة بالمتر المربع عشان أحدد القدرة المناسبة.",
    }
    return responses[lang]


def get_maintenance_schedule_response(lang: str) -> str:
    responses = {
        "en": (
            "For regular AC care, clean the filters every 2 to 4 weeks, do a basic check monthly, "
            "and schedule a full maintenance service every 6 months. If the AC is used heavily, "
            "check it more often."
        ),
        "ar": (
            "يفضل تنظيف الفلاتر كل 2 إلى 4 أسابيع، ومراجعة بسيطة كل شهر، وصيانة كاملة كل 6 شهور. "
            "ولو التكييف شغال لفترات طويلة، الأفضل تتابعه بشكل أكثر انتظامًا."
        ),
    }
    return responses[lang]


def is_room_capacity_question(user_input: str) -> bool:
    normalized = normalize_user_text(user_input)
    keywords = [
        "كام حصان",
        "حصان",
        "hp",
        "قدرة",
        "سعة",
        "يتحتاج",
        "يحتاج",
        "هتحتاج",
        "احسبلي",
        "احسبي",
        "احسب",
        "تكيف",
        "تكييف",
        "room size",
        "room area",
        "capacity",
    ]
    return any(keyword in normalized for keyword in keywords)


def is_maintenance_question(user_input: str) -> bool:
    normalized = normalize_user_text(user_input)
    keywords = [
        "الصيانة",
        "صيانة",
        "الصيانات",
        "الدورية",
        "الدوريه",
        "maintenance",
        "maintain",
        "service ac",
        "maintenance schedule",
        "مواعيد الصيانة",
        "اعمل الصيانة",
    ]
    return any(keyword in normalized for keyword in keywords)


def parse_room_size(message: str, assume_area: bool = False):
    normalized_message = normalize_user_text(message.lower())
    normalized_message = normalized_message.replace("×", "x").replace("أ—", "x")
    normalized_message = re.sub(r"\s+", " ", normalized_message).strip()

    dimension_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:x|\*|by)\s*(\d+(?:\.\d+)?)", normalized_message)
    if dimension_match:
        width = float(dimension_match.group(1))
        height = float(dimension_match.group(2))
        return {
            "kind": "dimensions",
            "width": width,
            "height": height,
            "area": width * height,
        }

    numbers = [float(number) for number in re.findall(r"\d+(?:\.\d+)?", normalized_message)]
    area_keywords = [
        "sqm",
        "sq m",
        "square metre",
        "square meter",
        "square metres",
        "square meters",
        "meter",
        "metre",
        "meters",
        "metres",
        "m2",
        "m²",
        "متر",
        "متر مربع",
        "مساحة",
        "المساحة",
    ]
    if len(numbers) == 1 and (assume_area or any(keyword in normalized_message for keyword in area_keywords)):
        return {"kind": "area", "area": numbers[0]}

    return None


def recommend_ac(message: str, lang: str):
    message_lower = message.lower()
    numbers = [int(number) for number in re.findall(r"\d+", message)]

    if "no budget" in message_lower or "not sure" in message_lower or "مش عارف" in message_lower:
        return {
            "en": "LG Inverter is a strong all-around choice if you want efficiency, quiet operation, and reliable cooling.",
            "ar": "تكييف LG إنفرتر اختيار قوي لو عايز كفاءة أعلى وهدوء وتبريد ثابت.",
        }[lang]

    room_size = parse_room_size(message)
    if room_size:
        hp = get_capacity_by_area(room_size["area"])
        sunny = any(word in message_lower for word in ["sun", "sunny", "شمس", "مشمس"])
        large_room_note = ""

        if room_size["area"] > 40:
            large_room_note = " " + get_large_room_note(lang)

        if sunny:
            if lang == "en":
                hp = f"slightly above {hp}"
            else:
                hp = f"أعلى من {hp} شوية"

        if room_size["kind"] == "dimensions":
            room_label_en = f"{room_size['width']:g} x {room_size['height']:g} meters"
            room_label_ar = f"{room_size['width']:g} x {room_size['height']:g} متر"
        else:
            room_label_en = f"{room_size['area']:g} square meters"
            room_label_ar = f"{room_size['area']:g} متر مربع"

        return {
            "en": f"For a room size of {room_label_en}, look for around {hp}. If the room gets strong sun, go a bit higher in capacity.{large_room_note}",
            "ar": f"لمساحة {room_label_ar} غالبًا تحتاج حوالي {hp}. ولو الغرفة مشمسة اختار قدرة أعلى شوية.{large_room_note}",
        }[lang]

    if len(numbers) == 1:
        budget = numbers[0]
        if budget <= 20000:
            return {
                "en": "Tornado or Fresh are the best budget-friendly options in this range.",
                "ar": "تورنيدو أو فريش من أفضل الاختيارات الاقتصادية في الفئة دي.",
            }[lang]
        if budget <= 30000:
            return {
                "en": "Sharp or Midea are solid mid-range choices with good value.",
                "ar": "شارب أو ميديا خيارات متوسطة ممتازة مقابل السعر.",
            }[lang]
        if budget <= 40000:
            return {
                "en": "LG Inverter is a very strong option in this budget range.",
                "ar": "LG إنفرتر من أقوى الاختيارات في الفئة السعرية دي.",
            }[lang]
        return {
            "en": "Carrier is a strong premium option if you want top-tier performance.",
            "ar": "كارير اختيار ممتاز لو عايز فئة أعلى وأداء قوي.",
        }[lang]

    return None


def get_capacity_recommendation(area: float, lang: str):
    if area <= 12:
        hp = "1.5 HP"
        note = ""
    elif area <= 18:
        hp = "2.25 HP"
        note = ""
    elif area <= 24:
        hp = "3 HP"
        note = ""
    elif area <= 32:
        hp = "4 HP"
        note = ""
    elif area <= 40:
        hp = "5 HP"
        note = ""
    elif area <= 60:
        hp = "5 to 6 HP"
        note = {
            "en": "This is a large space, so one high-capacity unit or two smaller units may be better.",
            "ar": "دي مساحة كبيرة، فممكن تكييف كبير واحد أو وحدتين أصغر يكونوا أنسب.",
        }[lang]
    elif area <= 100:
        hp = "6 to 8 HP"
        note = {
            "en": "This is a very large room, so you will likely need two units or a heavy-duty system.",
            "ar": "دي غرفة كبيرة جدًا، وغالبًا هتحتاج وحدتين أو نظام أقوى من المنزلي العادي.",
        }[lang]
    elif area <= 250:
        hp = "8 to 10 HP"
        note = {
            "en": "This size is beyond a typical home room, so multiple units or a commercial system is usually better.",
            "ar": "المساحة دي أكبر من غرفة منزلية عادية، فغالبًا تحتاج أكثر من وحدة أو نظام تجاري.",
        }[lang]
    else:
        hp = "more than 10 HP"
        note = {
            "en": "This is an unusually huge space, so you should consider a commercial HVAC solution instead of one regular AC.",
            "ar": "دي مساحة ضخمة جدًا، والأفضل لها نظام تكييف تجاري بدل تكييف منزلي واحد.",
        }[lang]
    return hp, note


def build_room_size_response(room_size: dict, lang: str, message: str = "") -> str:
    hp, extra_note = get_capacity_recommendation(room_size["area"], lang)
    message_lower = message.lower()
    sunny = any(word in message_lower for word in ["sun", "sunny", "شمس", "مشمس"])
    if sunny:
        hp = f"slightly above {hp}" if lang == "en" else f"أعلى من {hp} شوية"

    if room_size["kind"] == "dimensions":
        room_label_en = f"{room_size['width']:g} x {room_size['height']:g} meters"
        room_label_ar = f"{room_size['width']:g} x {room_size['height']:g} متر"
    else:
        room_label_en = f"{room_size['area']:g} square meters"
        room_label_ar = f"{room_size['area']:g} متر مربع"

    base_response = {
        "en": f"For a room size of {room_label_en}, look for around {hp}. If the room gets strong sun, go a bit higher in capacity.",
        "ar": f"لمساحة {room_label_ar} غالبًا تحتاج حوالي {hp}. ولو الغرفة مشمسة اختار قدرة أعلى شوية.",
    }[lang]
    return f"{base_response} {extra_note}".strip()


def parse_room_size(message: str, assume_area: bool = False):
    normalized_message = normalize_arabic_text(message.lower())
    normalized_message = normalized_message.replace("أ—", "x").replace("ط£â€”", "x").replace("×", "x")
    normalized_message = re.sub(r"\s+", " ", normalized_message).strip()

    dimension_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:x|\*|by)\s*(\d+(?:\.\d+)?)", normalized_message)
    if dimension_match:
        width = float(dimension_match.group(1))
        height = float(dimension_match.group(2))
        return {
            "kind": "dimensions",
            "width": width,
            "height": height,
            "area": width * height,
        }

    numbers = [float(number) for number in re.findall(r"\d+(?:\.\d+)?", normalized_message)]
    area_keywords = [
        "sqm",
        "sq m",
        "square metre",
        "square meter",
        "square metres",
        "square meters",
        "meter",
        "metre",
        "meters",
        "metres",
        "m2",
        "m²",
        "متر",
        "متر مربع",
        "مساحة",
        "المساحة",
    ]
    if len(numbers) == 1 and (assume_area or any(keyword in normalized_message for keyword in area_keywords)):
        return {"kind": "area", "area": numbers[0]}

    return None


def match_intent(user_input: str, lang: str, user_id: str = "guest"):
    user_input_clean = clean_text(normalize_user_text(user_input))
    logging.info("Matching intent for: %s", user_input)

    current_context = context_state.get(user_id)
    numeric_values = [int(number) for number in re.findall(r"\d+", user_input)]

    if current_context == "asking_budget" and len(numeric_values) == 1:
        return build_budget_response(numeric_values[0], lang)

    if current_context == "asking_room":
        inferred_room_size = parse_room_size(user_input, assume_area=True)
        if inferred_room_size is not None:
            return build_room_size_response(inferred_room_size, lang, user_input)
        vague_room_phrases = {
            "ar": ["صغيره", "صغيرة", "مش كبيرة", "كبيره", "كبيرة", "متوسطة", "واسعة"],
            "en": ["small room", "small", "not big", "medium room", "medium", "big room", "large room", "large"],
        }
        if any(phrase in user_input_clean for phrase in vague_room_phrases.get(lang, [])):
            return get_room_clarification_response(lang)

    context_shortcuts = {
        "step1": {
            "ar": {"لا": "not_cooling", "مش بيبرد": "not_cooling"},
            "en": {"no": "not_cooling", "not cooling": "not_cooling"},
        },
        "step2": {
            "ar": {"لا": "no_air", "مفيش": "no_air"},
            "en": {"no": "no_air", "no air": "no_air"},
        },
        "noise_check": {
            "ar": {"ايوه": "noise_yes", "في صوت": "noise_yes"},
            "en": {"yes": "noise_yes", "there is noise": "noise_yes"},
        },
    }

    if current_context == "noise_type":
        all_sounds_phrases = {
            "ar": ["التلاته", "كلهم", "كل التلاته", "الثلاثه", "كل الثلاثه"],
            "en": ["all three", "all of them", "all sounds", "the three of them"],
        }
        if any(phrase in user_input_clean for phrase in all_sounds_phrases.get(lang, [])):
            return get_noise_summary_response(lang)

    shortcuts_for_context = context_shortcuts.get(current_context, {}).get(lang, {})
    for shortcut, target_tag in shortcuts_for_context.items():
        if shortcut in user_input_clean:
            for intent in intents_data:
                if intent.get("tag") == target_tag:
                    if "context_set" in intent:
                        context_state[user_id] = intent["context_set"]
                    return random.choice(intent["responses"][lang])

    for intent in intents_data:
        if intent.get("context_filter") != current_context:
            continue
        patterns = intent.get("patterns", {}).get(lang, [])
        for pattern in patterns:
            pattern_clean = clean_text(normalize_arabic_text(pattern))
            if pattern_clean and pattern_clean in user_input_clean:
                if "context_set" in intent:
                    context_state[user_id] = intent["context_set"]
                return random.choice(intent["responses"][lang])
            if similarity(user_input_clean, pattern_clean) >= 0.6:
                if "context_set" in intent:
                    context_state[user_id] = intent["context_set"]
                return random.choice(intent["responses"][lang])

    if current_context == "asking_room":
        return get_room_clarification_response(lang)

    best_match = None
    highest_score = 0

    for intent in intents_data:
        if intent.get("tag") == "fallback":
            continue
        patterns = intent.get("patterns", {}).get(lang, [])
        for pattern in patterns:
            pattern_clean = clean_text(normalize_arabic_text(pattern))
            score = similarity(user_input_clean, pattern_clean)
            if score > highest_score:
                highest_score = score
                best_match = intent

    if best_match and highest_score >= 0.7:
        if "context_set" in best_match:
            context_state[user_id] = best_match["context_set"]
        return random.choice(best_match["responses"][lang])

    return None


def recommend_ac(message: str, lang: str):
    message_lower = message.lower()
    numbers = [int(number) for number in re.findall(r"\d+", message)]

    if "no budget" in message_lower or "not sure" in message_lower or "مش عارف" in message_lower:
        return {
            "en": "LG Inverter is a strong all-around choice if you want efficiency, quiet operation, and reliable cooling.",
            "ar": "تكييف LG إنفرتر اختيار قوي لو عايز كفاءة أعلى وهدوء وتبريد ثابت.",
        }[lang]

    room_size = parse_room_size(message)
    if room_size:
        return build_room_size_response(room_size, lang, message)

    if len(numbers) == 1:
        budget = numbers[0]
        if budget <= 20000:
            return {
                "en": "Tornado or Fresh are the best budget-friendly options in this range.",
                "ar": "تورنيدو أو فريش من أفضل الاختيارات الاقتصادية في الفئة دي.",
            }[lang]
        if budget <= 30000:
            return {
                "en": "Sharp or Midea are solid mid-range choices with good value.",
                "ar": "شارب أو ميديا خيارات متوسطة ممتازة مقابل السعر.",
            }[lang]
        if budget <= 40000:
            return {
                "en": "LG Inverter is a very strong option in this budget range.",
                "ar": "LG إنفرتر من أقوى الاختيارات في الفئة السعرية دي.",
            }[lang]
        return {
            "en": "Carrier is a strong premium option if you want top-tier performance.",
            "ar": "كارير اختيار ممتاز لو عايز فئة أعلى وأداء قوي.",
        }[lang]

    return None


class Base(DeclarativeBase):
    pass


engine = create_engine(DATABASE_URL)
Session = sessionmaker(bind=engine)


class Memory(Base):
    __tablename__ = "memories"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, default="guest")
    user_input: Mapped[str] = mapped_column(Text)
    diagnosis: Mapped[str] = mapped_column(Text)
    timestamp: Mapped[datetime.datetime] = mapped_column(DateTime, default=datetime.datetime.utcnow)


Base.metadata.create_all(engine)


def ensure_memory_schema():
    inspector = inspect(engine)
    columns = {column["name"] for column in inspector.get_columns("memories")}
    if "user_id" not in columns:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE memories ADD COLUMN user_id TEXT DEFAULT 'guest'"))


ensure_memory_schema()


class Negotiator:
    def __init__(self):
        self.deals = defaultdict(self._new_deal)

    @staticmethod
    def _new_deal():
        return {
            "budget": None,
            "room_size": None,
            "preferences": [],
            "current_offer": None,
            "counter_offers": [],
            "stage": "start",
            "min_price": 15000,
            "max_price": 50000,
        }

    def start_negotiation(self, user_id):
        self.deals[user_id] = self._new_deal()
        return self._get_stage_response("start")

    def process_negotiation(self, user_id, message, lang):
        deal = self.deals[user_id]
        message_lower = message.lower()
        numbers = [int(number) for number in re.findall(r"\d+", message)]

        if deal["stage"] == "start":
            if numbers:
                deal["budget"] = numbers[0]
                deal["stage"] = "specs"
                return self._get_stage_response("specs")[lang]
            return self._get_stage_response("budget_ask")[lang]

        if deal["stage"] == "specs":
            parsed_room_size = parse_room_size(message)
            if parsed_room_size or any(word in message_lower for word in ["room", "meter", "size", "متر", "غرفة", "مساحة"]):
                deal["room_size"] = message
            if any(word in message_lower for word in ["inverter", "quiet", "انفرتر", "هادئ"]):
                deal["preferences"].append(message)
            return self._get_first_offer(user_id)[lang]

        if deal["stage"] == "negotiate":
            if numbers and deal["current_offer"] is not None:
                counter = numbers[0]
                deal["counter_offers"].append(counter)

                if counter <= deal["min_price"]:
                    deal["stage"] = "final_offer"
                    return self._get_final_offer(user_id)[lang]

                current_price = deal["current_offer"]["price"]
                if counter < current_price:
                    if counter < current_price * 0.85:
                        deal["current_offer"]["price"] = max(deal["min_price"], counter + 1000)
                        return self._get_counter_offer(user_id)[lang]
                    return self._get_rejection(user_id, counter)[lang]

            if any(word in message_lower for word in ["ok", "deal", "yes", "موافق", "اتفق"]):
                deal["stage"] = "closed"
                return self._get_close(user_id)[lang]

            if any(word in message_lower for word in ["alternative", "option", "بديل", "اختيار"]):
                return self._get_alternative(user_id)[lang]

            return self._get_stage_response("negotiate")[lang]

        if deal["stage"] == "final_offer":
            if any(word in message_lower for word in ["yes", "ok", "deal", "موافق", "اتفق"]):
                deal["stage"] = "closed"
                return self._get_close(user_id)[lang]
            return self._get_final_offer(user_id)[lang]

        if deal["stage"] == "closed":
            return self._get_close(user_id)[lang]

        return self._get_stage_response("start")[lang]

    def _get_stage_response(self, stage):
        responses = {
            "start": {
                "en": "Let's negotiate the right AC for you. What's your budget?",
                "ar": "يلا نختار التكييف المناسب ليك. ميزانيتك كام؟",
            },
            "budget_ask": {
                "en": "Tell me your budget in EGP and I'll suggest a fitting option.",
                "ar": "قولّي ميزانيتك كام بالجنيه وأنا أرشح لك اختيار مناسب.",
            },
            "specs": {
                "en": "Nice. What is your room size, and do you prefer inverter or quiet operation?",
                "ar": "تمام. مساحة الغرفة كام، وعايز إنفرتر أو تشغيل هادئ؟",
            },
            "negotiate": {
                "en": "This option fits your budget well. If you want, send a counter-offer or ask for an alternative.",
                "ar": "الاختيار ده مناسب لميزانيتك. لو حابب ابعت سعر مناسب ليك أو اطلب بديل.",
            },
        }
        return responses[stage]

    def _get_first_offer(self, user_id):
        deal = self.deals[user_id]
        budget = deal["budget"] or deal["min_price"]

        if budget <= 20000:
            price, model = 16500, "Tornado 1.5 Ton"
        elif budget <= 30000:
            price, model = 26500, "Fresh 2 Ton Inverter"
        elif budget <= 40000:
            price, model = 35500, "LG 2.25 Ton Inverter"
        else:
            price, model = 42500, "Carrier Premium"

        deal["current_offer"] = {"model": model, "price": price}
        deal["stage"] = "negotiate"

        return {
            "en": f"Based on your budget, a good option is {model} for around {price} EGP. If you want, I can suggest an alternative or help negotiate.",
            "ar": f"بناءً على ميزانيتك، اختيار مناسب هو {model} بسعر حوالي {price} جنيه. ولو تحب أقدر أقولك بديل أو نكمل تفاوض.",
        }

    def _get_alternative(self, user_id):
        offer = self.deals[user_id]["current_offer"]
        if offer is None:
            return {
                "en": "I can suggest an alternative after I know your budget first.",
                "ar": "أقدر أقولك بديل بعد ما أعرف ميزانيتك الأول.",
            }

        alternatives = {
            "Tornado 1.5 Ton": "Fresh 1.5 Ton",
            "Fresh 2 Ton Inverter": "Sharp 2.25 Ton",
            "LG 2.25 Ton Inverter": "Sharp Digital Inverter",
            "Carrier Premium": "LG Dual Inverter Premium",
        }
        alternative = alternatives.get(offer["model"], "a similar inverter model")
        return {
            "en": f"Another good alternative to {offer['model']} would be {alternative}.",
            "ar": f"بديل مناسب لـ {offer['model']} ممكن يكون {alternative}.",
        }

    def _get_counter_offer(self, user_id):
        offer = self.deals[user_id]["current_offer"]
        return {
            "en": f"I can get closer to your budget. My updated offer is {offer['price']} EGP for {offer['model']}.",
            "ar": f"أقدر أقرب لك في السعر. العرض المحدث هو {offer['price']} جنيه لـ {offer['model']}.",
        }

    def _get_rejection(self, user_id, counter):
        offer = self.deals[user_id]["current_offer"]
        return {
            "en": f"{counter} EGP is too low for {offer['model']}. The current offer of {offer['price']} EGP is already competitive.",
            "ar": f"سعر {counter} جنيه قليل على {offer['model']}. العرض الحالي {offer['price']} جنيه بالفعل مناسب.",
        }

    def _get_final_offer(self, user_id):
        offer = self.deals[user_id]["current_offer"]
        return {
            "en": f"My final offer is {offer['price']} EGP for {offer['model']}. This is the best I can do.",
            "ar": f"آخر سعر أقدر أوصله هو {offer['price']} جنيه لـ {offer['model']}. ده أفضل عرض ممكن.",
        }

    def _get_close(self, user_id):
        offer = self.deals[user_id]["current_offer"]
        if offer is None:
            return {
                "en": "Tell me your budget and I will help you choose the right AC.",
                "ar": "قولّي ميزانيتك وأنا أساعدك تختار التكييف المناسب.",
            }
        return {
            "en": f"Great choice. {offer['model']} fits your needs well. I can also help with installation or maintenance.",
            "ar": f"اختيار موفق. {offer['model']} مناسب لاحتياجك، ولو تحب أساعدك في التركيب أو الصيانة.",
        }


class Chatbot:
    def __init__(self):
        self.session = Session()
        self.negotiator = Negotiator()
        self.current_memory_ids = {}
        self.fallback = {
            "en": "Sorry, I didn't understand. You can ask about AC problems, brands, installation, maintenance, or buying advice.",
            "ar": "مفهمتش السؤال بشكل كفاية. تقدر تسألني عن مشاكل التكييف أو الماركات أو التركيب أو الصيانة أو الشراء.",
        }

    def get_response(self, user_input, user_id="guest", conversation_id=None):
        if not user_input.strip():
            fallback = self.fallback.get(conversation_languages.get(user_id, "en"), self.fallback["en"])
            return fallback, conversation_id

        if is_reset_command(user_input):
            return self.reset_conversation(user_id), None

        lang = resolve_language(user_input, user_id)
        message_parts = split_compound_message(user_input)
        responses = []
        seen_responses = set()

        for part in message_parts:
            response = self._get_single_response(part, user_id, lang)
            if response and response not in seen_responses:
                responses.append(response)
                seen_responses.add(response)

        if not responses:
            ai_response = ask_ai_fallback(user_input, lang)
            if ai_response:
                memory_id = self.save_memory(user_id, user_input, f"[AI_FALLBACK] {ai_response}", conversation_id)
                return ai_response, memory_id

            log_missed_question(user_input, lang, user_id)
            fallback = self.fallback.get(lang, self.fallback["en"])
            memory_id = self.save_memory(user_id, user_input, fallback, conversation_id)
            return fallback, memory_id

        final_response = "\n\n".join(responses)
        memory_id = self.save_memory(user_id, user_input, final_response, conversation_id)
        return final_response, memory_id

    def _get_single_response(self, user_input, user_id, lang):
        message_lower = user_input.lower()

        learned_answer = find_learned_answer(user_input, lang)
        if learned_answer:
            return learned_answer

        if is_room_capacity_question(user_input):
            inferred_room_size = parse_room_size(user_input, assume_area=True)
            if inferred_room_size is not None:
                return build_room_size_response(inferred_room_size, lang, user_input)
            return get_room_clarification_response(lang)

        if is_maintenance_question(user_input):
            return get_maintenance_schedule_response(lang)

        intent_reply = match_intent(user_input, lang, user_id)
        if intent_reply:
            return intent_reply

        recommendation = recommend_ac(user_input, lang)
        if recommendation:
            return recommendation

        negotiation_keywords = [
            "deal",
            "price",
            "budget",
            "offer",
            "negotiate",
            "alternative",
            "option",
            "buy",
            "سعر",
            "ميزانية",
            "عرض",
            "تفاوض",
            "بديل",
            "اشتري",
            "شراء",
        ]
        should_negotiate = (
            self.negotiator.deals[user_id]["stage"] != "start"
            or any(keyword in message_lower for keyword in negotiation_keywords)
        )
        if should_negotiate:
            return self.negotiator.process_negotiation(user_id, user_input, lang)

        return None

    def save_memory(self, user_id, user_input, diagnosis, conversation_id=None):
        try:
            memory = None
            memory_id = conversation_id or self.current_memory_ids.get(user_id)
            if memory_id is not None:
                memory = self.session.get(Memory, memory_id)
                if memory is not None and memory.user_id != user_id:
                    memory = None

            formatted_user_input = f"User: {user_input}"
            formatted_diagnosis = f"Bot: {diagnosis}"

            if memory is None:
                memory = Memory(user_id=user_id, user_input=formatted_user_input, diagnosis=formatted_diagnosis)
                self.session.add(memory)
                self.session.flush()
                self.current_memory_ids[user_id] = memory.id
            else:
                memory.user_input = f"{memory.user_input}\n{formatted_user_input}"
                memory.diagnosis = f"{memory.diagnosis}\n{formatted_diagnosis}"
                memory.timestamp = datetime.datetime.utcnow()

            self.session.commit()
            self.current_memory_ids[user_id] = memory.id
            return memory.id
        except Exception as exc:
            logging.error("Failed to save memory: %s", exc)
            self.session.rollback()
            return conversation_id

    def reset_conversation(self, user_id="guest"):
        context_state.pop(user_id, None)
        conversation_languages.pop(user_id, None)
        self.negotiator.deals.pop(user_id, None)
        self.current_memory_ids.pop(user_id, None)
        return "تم بدء محادثة جديدة. ازاي اقدر اساعدك؟"

    def get_all_memories(self, user_id="guest", limit=50):
        memories = (
            self.session.query(Memory)
            .filter(Memory.user_id == user_id)
            .order_by(Memory.timestamp.desc())
            .limit(limit)
            .all()
        )
        return [
            {
                "id": memory.id,
                "user_id": memory.user_id,
                "input": memory.user_input,
                "diagnosis": memory.diagnosis,
                "timestamp": memory.timestamp.isoformat(),
            }
            for memory in memories
        ]

    def clear_memories(self, user_id="guest"):
        try:
            self.session.query(Memory).filter(Memory.user_id == user_id).delete()
            self.session.commit()
            self.current_memory_ids.pop(user_id, None)
            return True
        except Exception as exc:
            logging.error("Failed to clear memories: %s", exc)
            self.session.rollback()
            return False


if __name__ == "__main__":
    print("This project now uses FastAPI. Run: uvicorn main:app --reload")
