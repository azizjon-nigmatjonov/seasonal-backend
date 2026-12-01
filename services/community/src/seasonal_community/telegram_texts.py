"""Every word the bot says, in the person's language."""

from datetime import datetime
from html import escape
from typing import Literal
from zoneinfo import ZoneInfo

from seasonal_common.settings import get_settings

Lang = Literal["uz", "ru", "en"]

DAYS = {
    "uz": "du se chor pay jum shan yak",
    "ru": "пн вт ср чт пт сб вс",
    "en": "Mon Tue Wed Thu Fri Sat Sun",
}
MONTHS = {
    "uz": "yan fev mar apr may iyn iyl avg sen okt noy dek",
    "ru": "янв фев мар апр мая июн июл авг сен окт ноя дек",
    "en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec",
}
WORDS: dict[str, dict[str, str]] = {
    "uz": {
        "asked": "{actor} safaringizga qo‘shilmoqchi",
        "accepted": "{actor} sizni guruhga qabul qildi. Telefon va Telegramlar safar sahifasida.",
        "declined": "{actor} so‘rovingizni qabul qilmadi",
        "removed": "{actor} sizni guruhdan chiqardi",
        "left": "{actor} safaringizdan chiqdi",
        "changed": "{actor} vaqt yoki joyni o‘zgartirdi",
        "cancelled": "{actor} safarni bekor qildi",
        "yes": "Ha",
        "no": "Yo‘q",
        "sure": "Ha, rad etish",
        "back": "Orqaga",
        "open": "Saytda ko‘rish",
        "car": "Mashinasi bor, {n} kishini oladi",
        "no_car": "Mashinada joy kerak",
        "ski": "Chang‘ida {n} yil",
        "snowboard": "Snoubordda {n} yil",
        "was_accepted": "Qabul qildingiz.",
        "was_declined": "Rad etdingiz.",
        "was_taken_back": "So‘rovni qaytarib oldi.",
        "was_closed": "Bu safar endi ochiq emas.",
        "full": "Guruh to‘lgan. Uni saytda kattalashtiring.",
        "again": "Hozir bo‘lmadi. Birozdan keyin urining.",
        "start": "Bu yerga safar so‘rovlari va javoblari keladi. Ulash uchun sahifangizni oching.",
        "old": "Bu havola eskirgan. Sahifangizdan yangisini oling.",
        "linked": "Ulandi: {actor}. Safar so‘rovlari va javoblari shu yerga keladi. "
        "To‘xtatish: /stop",
        "taken": "Bu Telegram {actor} hisobiga ulangan. Avval /stop yuboring.",
        "signed_out": "Parol o‘zgargani uchun Telegram uzildi. Qayta ulash uchun "
        "sahifangizni oching.",
        "stopped": "To‘xtatildi. Qayta ulash uchun sahifangizni oching.",
        "not_linked": "Bu chat ulanmagan.",
        "me": "Sahifamni ochish",
        "stop": "Bildirishnomalarni to‘xtatish",
    },
    "ru": {
        "asked": "{actor} просится в вашу поездку",
        "accepted": "Вас приняли в группу: {actor}. Телефоны и Телеграм на странице поездки.",
        "declined": "Вашу заявку не приняли: {actor}",
        "removed": "Вас убрали из группы: {actor}",
        "left": "{actor} больше не едет с вами",
        "changed": "Изменилось время или место: {actor}",
        "cancelled": "Поездка отменена: {actor}",
        "yes": "Да",
        "no": "Нет",
        "sure": "Да, отклонить",
        "back": "Назад",
        "open": "Открыть на сайте",
        "car": "На машине, возьмёт людей: {n}",
        "no_car": "Нужно место в машине",
        "ski": "На лыжах, лет: {n}",
        "snowboard": "На сноуборде, лет: {n}",
        "was_accepted": "Вы приняли.",
        "was_declined": "Вы отклонили.",
        "was_taken_back": "Заявку отозвали.",
        "was_closed": "Эта поездка больше не открыта.",
        "full": "Группа собрана. Увеличьте её на сайте.",
        "again": "Сейчас не получилось. Попробуйте чуть позже.",
        "start": "Сюда приходят заявки в поездки и ответы. Чтобы подключить, откройте свою "
        "страницу.",
        "old": "Эта ссылка устарела. Возьмите новую на своей странице.",
        "linked": "Подключено: {actor}. Заявки в поездки и ответы придут сюда. Остановить: /stop",
        "taken": "Этот Телеграм подключён к аккаунту {actor}. Сначала отправьте /stop.",
        "signed_out": "Пароль изменился, поэтому Телеграм отключён. Чтобы подключить снова, "
        "откройте свою страницу.",
        "stopped": "Остановлено. Чтобы подключить снова, откройте свою страницу.",
        "not_linked": "Этот чат не подключён.",
        "me": "Открыть мою страницу",
        "stop": "Остановить уведомления",
    },
    "en": {
        "asked": "{actor} asks to join your trip",
        "accepted": "{actor} accepted you. Phones and Telegram are on the trip's page.",
        "declined": "{actor} did not accept your request",
        "removed": "{actor} removed you from the group",
        "left": "{actor} left your trip",
        "changed": "{actor} changed the time or the place",
        "cancelled": "{actor} cancelled the trip",
        "yes": "Yes",
        "no": "No",
        "sure": "Yes, decline",
        "back": "Back",
        "open": "Open on the site",
        "car": "Has a car, can take people: {n}",
        "no_car": "Needs a seat",
        "ski": "Skiing, years: {n}",
        "snowboard": "Snowboarding, years: {n}",
        "was_accepted": "You accepted.",
        "was_declined": "You declined.",
        "was_taken_back": "The request was taken back.",
        "was_closed": "This trip is no longer open.",
        "full": "The group is full. Make it bigger on the site.",
        "again": "It did not work. Try again in a moment.",
        "start": "Trip requests and answers come here. To connect, open your page.",
        "old": "This link is too old. Get a new one on your page.",
        "linked": "Connected: {actor}. Trip requests and answers will come here. To stop: /stop",
        "taken": "This Telegram is connected to {actor}. Send /stop first.",
        "signed_out": "The password changed, so Telegram was disconnected. To connect again, open "
        "your page.",
        "stopped": "Stopped. To connect again, open your page.",
        "not_linked": "This chat is not connected.",
        "me": "Open my page",
        "stop": "Stop notifications",
    },
}


def word(lang: str, key: str, **values: object) -> str:
    shown = {k: written(str(v)) if "." in str(v) else escape(str(v)) for k, v in values.items()}
    return WORDS[lang][key].format(**shown)


def language(code: str | None) -> Lang:
    """From a Telegram app's language."""
    short = (code or "")[:2]
    return short if short in WORDS else "uz"


def when(at: datetime, lang: str) -> str:
    local = at.astimezone(ZoneInfo(get_settings().timezone))
    month = MONTHS[lang].split()[local.month - 1]
    day = f"{local.day}-{month}" if lang == "uz" else f"{local.day} {month}"
    return f"{DAYS[lang].split()[local.weekday()]}, {day} {local:%H:%M}"


def written(text: str) -> str:
    """What people wrote. Telegram makes no links inside <code>."""
    return f"<code>{escape(text)}</code>"


def page(lang: str, path: str) -> str | None:
    """An address for a button. Telegram accepts public ones only."""
    base = get_settings().app_url.rstrip("/")
    return f"{base}{'' if lang == 'uz' else f'/{lang}'}{path}" if base.startswith("https") else None
