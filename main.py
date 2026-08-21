import asyncio
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ReplyKeyboardMarkup,
    KeyboardButton,
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler


# ============================================================
# НАСТРОЙКИ
# ============================================================

BASE_DIR = Path(__file__).resolve().parent
TOKEN_FILE = BASE_DIR / "token.txt"
DB_FILE = BASE_DIR / "habit_bot.db"

MOSCOW_TZ = ZoneInfo("Europe/Moscow")

XP_PER_COMPLETION = 15


# ============================================================
# ТОКЕН
# ============================================================

if not TOKEN_FILE.exists():
    raise FileNotFoundError(
        "Файл token.txt не найден. Создай его рядом с main.py."
    )

TOKEN = TOKEN_FILE.read_text(encoding="utf-8").strip()

if not TOKEN:
    raise ValueError("Файл token.txt пустой.")


# ============================================================
# BOT / DISPATCHER
# ============================================================

bot = Bot(token=TOKEN)

dp = Dispatcher(storage=MemoryStorage())

scheduler = AsyncIOScheduler(timezone=MOSCOW_TZ)


# ============================================================
# СОСТОЯНИЯ ДОБАВЛЕНИЯ ПРИВЫЧКИ
# ============================================================

class AddHabit(StatesGroup):
    name = State()
    emoji = State()
    time = State()


# ============================================================
# БАЗА ДАННЫХ
# ============================================================

def get_connection():
    connection = sqlite3.connect(DB_FILE)
    connection.row_factory = sqlite3.Row
    return connection


def init_db():
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            xp INTEGER DEFAULT 0,
            level INTEGER DEFAULT 1,
            current_streak INTEGER DEFAULT 0,
            best_streak INTEGER DEFAULT 0
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS habits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            emoji TEXT NOT NULL,
            reminder_time TEXT NOT NULL,
            active INTEGER DEFAULT 1
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS completions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            habit_id INTEGER NOT NULL,
            completion_date TEXT NOT NULL,
            UNIQUE(habit_id, completion_date)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS achievements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            code TEXT NOT NULL,
            unlocked_at TEXT NOT NULL,
            UNIQUE(user_id, code)
        )
    """)

    connection.commit()
    connection.close()


# ============================================================
# ПОЛЬЗОВАТЕЛЬ
# ============================================================

def ensure_user(user_id: int):
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        "SELECT user_id FROM users WHERE user_id = ?",
        (user_id,)
    )

    if cursor.fetchone() is None:
        cursor.execute(
            """
            INSERT INTO users (user_id, xp, level, current_streak, best_streak)
            VALUES (?, 0, 1, 0, 0)
            """,
            (user_id,)
        )

    connection.commit()
    connection.close()


def get_user(user_id: int):
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        "SELECT * FROM users WHERE user_id = ?",
        (user_id,)
    )

    user = cursor.fetchone()

    connection.close()

    return user


# ============================================================
# XP / УРОВЕНЬ
# ============================================================

def calculate_level(xp: int) -> int:
    return xp // 100 + 1


def add_xp(user_id: int, amount: int):
    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        "SELECT xp FROM users WHERE user_id = ?",
        (user_id,)
    )

    row = cursor.fetchone()

    if row is None:
        connection.close()
        return 1, amount

    old_level = calculate_level(row["xp"])

    new_xp = row["xp"] + amount
    new_level = calculate_level(new_xp)

    cursor.execute(
        """
        UPDATE users
        SET xp = ?, level = ?
        WHERE user_id = ?
        """,
        (new_xp, new_level, user_id)
    )

    connection.commit()
    connection.close()

    return old_level, new_level


# ============================================================
# КЛАВИАТУРЫ
# ============================================================

main_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(text="➕ Добавить"),
            KeyboardButton(text="📋 Список"),
        ],
        [
            KeyboardButton(text="📊 Статистика"),
            KeyboardButton(text="👤 Профиль"),
        ],
    ],
    resize_keyboard=True
)


emoji_keyboard = InlineKeyboardMarkup(
    inline_keyboard=[
        [
            InlineKeyboardButton(
                text="🏃 Бег",
                callback_data="emoji:🏃"
            ),
            InlineKeyboardButton(
                text="📚 Учёба",
                callback_data="emoji:📚"
            ),
            InlineKeyboardButton(
                text="💧 Вода",
                callback_data="emoji:💧"
            ),
        ],
        [
            InlineKeyboardButton(
                text="🧘 Медитация",
                callback_data="emoji:🧘"
            ),
            InlineKeyboardButton(
                text="💪 Спорт",
                callback_data="emoji:💪"
            ),
            InlineKeyboardButton(
                text="🥗 Питание",
                callback_data="emoji:🥗"
            ),
        ],
        [
            InlineKeyboardButton(
                text="😴 Сон",
                callback_data="emoji:😴"
            ),
            InlineKeyboardButton(
                text="🎵 Музыка",
                callback_data="emoji:🎵"
            ),
        ],
        [
            InlineKeyboardButton(
                text="✏️ Свой эмодзи",
                callback_data="emoji:custom"
            )
        ]
    ]
)


# ============================================================
# START
# ============================================================

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):

    await state.clear()

    user_id = message.from_user.id

    ensure_user(user_id)

    await message.answer(
        "🌿 <b>HABIT BOT</b>\n\n"
        "Добро пожаловать!\n\n"
        "Отслеживай привычки, получай XP, "
        "повышай уровень и формируй серии 🔥",
        reply_markup=main_keyboard,
        parse_mode="HTML"
    )


# ============================================================
# ДОБАВЛЕНИЕ ПРИВЫЧКИ
# ============================================================

@dp.message(F.text == "➕ Добавить")
async def add_habit_start(message: Message, state: FSMContext):

    await state.clear()

    await state.set_state(AddHabit.name)

    await message.answer(
        "🌱 <b>Напиши название привычки:</b>",
        parse_mode="HTML"
    )


@dp.message(AddHabit.name)
async def add_habit_name(message: Message, state: FSMContext):

    name = message.text.strip()

    if not name:
        await message.answer(
            "❗ Название не может быть пустым."
        )
        return

    if len(name) > 100:
        await message.answer(
            "❗ Название слишком длинное.\n"
            "Максимум — 100 символов."
        )
        return

    await state.update_data(name=name)

    await state.set_state(AddHabit.emoji)

    await message.answer(
        "🎨 <b>Выбери эмодзи для привычки:</b>",
        reply_markup=emoji_keyboard,
        parse_mode="HTML"
    )


# ============================================================
# ВЫБОР ЭМОДЗИ
# ============================================================

@dp.callback_query(F.data.startswith("emoji:"))
async def emoji_callback(
    callback: CallbackQuery,
    state: FSMContext
):

    emoji = callback.data.split(":", 1)[1]

    if emoji == "custom":

        await callback.message.edit_text(
            "✏️ <b>Отправь свой эмодзи:</b>",
            parse_mode="HTML"
        )

        await state.set_state(AddHabit.emoji)

        await callback.answer()

        return

    await state.update_data(emoji=emoji)

    await state.set_state(AddHabit.time)

    await callback.message.edit_text(
        f"🎨 Выбрано: {emoji}\n\n"
        "⏰ <b>Во сколько ставить напоминание?</b>\n\n"
        "Например: <code>18:30</code>",
        parse_mode="HTML"
    )

    await callback.answer("Эмодзи выбрано!")


# ============================================================
# СОБСТВЕННЫЙ ЭМОДЗИ
# ============================================================

@dp.message(AddHabit.emoji)
async def custom_emoji(
    message: Message,
    state: FSMContext
):

    emoji = message.text.strip()

    if not emoji:
        await message.answer(
            "❗ Отправь эмодзи."
        )
        return

    if len(emoji) > 10:
        await message.answer(
            "❗ Пожалуйста, отправь один эмодзи."
        )
        return

    await state.update_data(emoji=emoji)

    await state.set_state(AddHabit.time)

    await message.answer(
        "⏰ <b>Во сколько ставить напоминание?</b>\n\n"
        "Например: <code>18:30</code>",
        parse_mode="HTML"
    )


# ============================================================
# ВРЕМЯ
# ============================================================

def valid_time(time_text: str) -> bool:

    try:
        datetime.strptime(time_text, "%H:%M")
        return True
    except ValueError:
        return False


@dp.message(AddHabit.time)
async def add_habit_time(
    message: Message,
    state: FSMContext
):

    reminder_time = message.text.strip()

    if not valid_time(reminder_time):

        await message.answer(
            "❗ Неверный формат времени.\n\n"
            "Используй формат:\n"
            "<code>18:30</code>",
            parse_mode="HTML"
        )

        return

    data = await state.get_data()

    name = data["name"]
    emoji = data["emoji"]

    user_id = message.from_user.id

    ensure_user(user_id)

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        INSERT INTO habits
        (user_id, name, emoji, reminder_time, active)
        VALUES (?, ?, ?, ?, 1)
        """,
        (
            user_id,
            name,
            emoji,
            reminder_time
        )
    )

    connection.commit()
    connection.close()

    await state.clear()

    await message.answer(
        "✅ <b>ПРИВЫЧКА СОЗДАНА!</b>\n\n"
        f"{emoji} <b>{name}</b>\n"
        f"⏰ Напоминание каждый день в "
        f"{reminder_time} МСК",
        reply_markup=main_keyboard,
        parse_mode="HTML"
    )


# ============================================================
# СПИСОК ПРИВЫЧЕК
# ============================================================

@dp.message(F.text == "📋 Список")
async def habits_list(message: Message):

    user_id = message.from_user.id

    ensure_user(user_id)

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT *
        FROM habits
        WHERE user_id = ?
        AND active = 1
        ORDER BY reminder_time
        """,
        (user_id,)
    )

    habits = cursor.fetchall()

    connection.close()

    if not habits:

        await message.answer(
            "📋 <b>ТВОИ ПРИВЫЧКИ</b>\n\n"
            "Пока привычек нет.\n\n"
            "Нажми «➕ Добавить», чтобы создать первую.",
            parse_mode="HTML"
        )

        return

    today = datetime.now(MOSCOW_TZ).date().isoformat()

    for habit in habits:

        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute(
            """
            SELECT id
            FROM completions
            WHERE habit_id = ?
            AND completion_date = ?
            """,
            (habit["id"], today)
        )

        completed = cursor.fetchone() is not None

        connection.close()

        status = "✅" if completed else "⬜"

        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✅ Выполнить",
                        callback_data=f"complete:{habit['id']}"
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="⏰ Время",
                        callback_data=f"time:{habit['id']}"
                    ),
                    InlineKeyboardButton(
                        text="🗑 Удалить",
                        callback_data=f"delete:{habit['id']}"
                    )
                ]
            ]
        )

        await message.answer(
            f"{status} {habit['emoji']} <b>{habit['name']}</b>\n"
            f"⏰ {habit['reminder_time']} МСК",
            reply_markup=keyboard,
            parse_mode="HTML"
        )


# ============================================================
# ВЫПОЛНЕНИЕ
# ============================================================

@dp.callback_query(F.data.startswith("complete:"))
async def complete_habit(
    callback: CallbackQuery
):

    user_id = callback.from_user.id

    habit_id = int(callback.data.split(":")[1])

    ensure_user(user_id)

    today = datetime.now(MOSCOW_TZ).date().isoformat()

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT *
        FROM habits
        WHERE id = ?
        AND user_id = ?
        AND active = 1
        """,
        (habit_id, user_id)
    )

    habit = cursor.fetchone()

    if habit is None:

        connection.close()

        await callback.answer(
            "Привычка не найдена.",
            show_alert=True
        )

        return

    cursor.execute(
        """
        SELECT id
        FROM completions
        WHERE habit_id = ?
        AND completion_date = ?
        """,
        (habit_id, today)
    )

    already_completed = cursor.fetchone()

    if already_completed:

        connection.close()

        await callback.answer(
            "Ты уже выполнил эту привычку сегодня! 🔥",
            show_alert=True
        )

        return

    cursor.execute(
        """
        INSERT INTO completions
        (user_id, habit_id, completion_date)
        VALUES (?, ?, ?)
        """,
        (
            user_id,
            habit_id,
            today
        )
    )

    connection.commit()
    connection.close()

    old_level, new_level = add_xp(
        user_id,
        XP_PER_COMPLETION
    )

    await update_streak(user_id)

    await check_achievements(user_id)

    text = (
        "🏆 <b>+15 XP</b>\n\n"
        f"{habit['emoji']} {habit['name']}\n\n"
        "🔥 Привычка выполнена!"
    )

    if new_level > old_level:

        text += (
            f"\n\n🎉 <b>НОВЫЙ УРОВЕНЬ!</b>\n"
            f"⭐ Уровень {new_level}"
        )

    await callback.message.edit_text(
        text,
        parse_mode="HTML"
    )

    await callback.answer("Выполнено! 🔥")


# ============================================================
# УДАЛЕНИЕ
# ============================================================

@dp.callback_query(F.data.startswith("delete:"))
async def delete_habit(
    callback: CallbackQuery
):

    user_id = callback.from_user.id

    habit_id = int(callback.data.split(":")[1])

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        UPDATE habits
        SET active = 0
        WHERE id = ?
        AND user_id = ?
        """,
        (habit_id, user_id)
    )

    connection.commit()
    connection.close()

    await callback.message.edit_text(
        "🗑 <b>Привычка удалена.</b>",
        parse_mode="HTML"
    )

    await callback.answer("Удалено")


# ============================================================
# ВРЕМЯ ПРИВЫЧКИ
# ============================================================

@dp.callback_query(F.data.startswith("time:"))
async def habit_time(
    callback: CallbackQuery
):

    habit_id = int(
        callback.data.split(":")[1]
    )

    user_id = callback.from_user.id

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT *
        FROM habits
        WHERE id = ?
        AND user_id = ?
        """,
        (habit_id, user_id)
    )

    habit = cursor.fetchone()

    connection.close()

    if habit is None:

        await callback.answer(
            "Привычка не найдена.",
            show_alert=True
        )

        return

    await callback.answer(
        f"Напоминание: {habit['reminder_time']} МСК",
        show_alert=True
    )


# ============================================================
# СЕРИИ
# ============================================================

async def update_streak(user_id: int):

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT DISTINCT completion_date
        FROM completions
        WHERE user_id = ?
        ORDER BY completion_date DESC
        """,
        (user_id,)
    )

    rows = cursor.fetchall()

    dates = {
        datetime.strptime(
            row["completion_date"],
            "%Y-%m-%d"
        ).date()
        for row in rows
    }

    today = datetime.now(MOSCOW_TZ).date()

    current = 0
    check_date = today

    while check_date in dates:

        current += 1
        check_date -= timedelta(days=1)

    best = 0
    sorted_dates = sorted(dates)

    if sorted_dates:

        streak = 1

        for i in range(1, len(sorted_dates)):

            if sorted_dates[i] == sorted_dates[i - 1] + timedelta(days=1):
                streak += 1
            else:
                streak = 1

            best = max(best, streak)

        best = max(best, 1)

    cursor.execute(
        """
        UPDATE users
        SET current_streak = ?,
            best_streak = ?
        WHERE user_id = ?
        """,
        (
            current,
            best,
            user_id
        )
    )

    connection.commit()
    connection.close()


# ============================================================
# ДОСТИЖЕНИЯ
# ============================================================

ACHIEVEMENTS = {
    "first": (
        "🌱 Первый шаг",
        "Первое выполнение привычки"
    ),
    "ten": (
        "🔟 Десятка",
        "10 выполнений"
    ),
    "fifty": (
        "🏅 Полтинник",
        "50 выполнений"
    ),
    "master": (
        "🏆 Мастер привычек",
        "100 выполнений"
    ),
    "week": (
        "🔥 Неделя",
        "Серия 7 дней"
    ),
    "month": (
        "💪 Месяц силы",
        "Серия 30 дней"
    ),
}


async def check_achievements(user_id: int):

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT COUNT(*) AS total
        FROM completions
        WHERE user_id = ?
        """,
        (user_id,)
    )

    total = cursor.fetchone()["total"]

    cursor.execute(
        """
        SELECT current_streak
        FROM users
        WHERE user_id = ?
        """,
        (user_id,)
    )

    user = cursor.fetchone()

    streak = user["current_streak"]

    checks = []

    if total >= 1:
        checks.append("first")

    if total >= 10:
        checks.append("ten")

    if total >= 50:
        checks.append("fifty")

    if total >= 100:
        checks.append("master")

    if streak >= 7:
        checks.append("week")

    if streak >= 30:
        checks.append("month")

    new_achievements = []

    for code in checks:

        cursor.execute(
            """
            SELECT id
            FROM achievements
            WHERE user_id = ?
            AND code = ?
            """,
            (user_id, code)
        )

        if cursor.fetchone() is None:

            cursor.execute(
                """
                INSERT INTO achievements
                (user_id, code, unlocked_at)
                VALUES (?, ?, ?)
                """,
                (
                    user_id,
                    code,
                    datetime.now(MOSCOW_TZ).isoformat()
                )
            )

            new_achievements.append(code)

    connection.commit()
    connection.close()

    return new_achievements


# ============================================================
# СТАТИСТИКА
# ============================================================

@dp.message(F.text == "📊 Статистика")
async def statistics(message: Message):

    user_id = message.from_user.id

    ensure_user(user_id)

    user = get_user(user_id)

    today = datetime.now(
        MOSCOW_TZ
    ).date().isoformat()

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT COUNT(*)
        FROM completions
        WHERE user_id = ?
        """,
        (user_id,)
    )

    total = cursor.fetchone()[0]

    cursor.execute(
        """
        SELECT COUNT(*)
        FROM completions
        WHERE user_id = ?
        AND completion_date = ?
        """,
        (
            user_id,
            today
        )
    )

    today_count = cursor.fetchone()[0]

    cursor.execute(
        """
        SELECT COUNT(*)
        FROM habits
        WHERE user_id = ?
        AND active = 1
        """,
        (user_id,)
    )

    active = cursor.fetchone()[0]

    connection.close()

    await message.answer(
        "📊 <b>СТАТИСТИКА</b>\n\n"
        f"⭐ Уровень: <b>{user['level']}</b>\n"
        f"🏆 XP: <b>{user['xp']}</b>\n\n"
        f"✅ Выполнено всего: <b>{total}</b>\n"
        f"📅 Выполнено сегодня: <b>{today_count}</b>\n"
        f"🌱 Активных привычек: <b>{active}</b>\n\n"
        f"🔥 Текущая серия: <b>{user['current_streak']}</b>\n"
        f"🏅 Лучшая серия: <b>{user['best_streak']}</b>",
        parse_mode="HTML"
    )


# ============================================================
# ПРОФИЛЬ
# ============================================================

@dp.message(F.text == "👤 Профиль")
async def profile(message: Message):

    user_id = message.from_user.id

    ensure_user(user_id)

    user = get_user(user_id)

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT COUNT(*)
        FROM completions
        WHERE user_id = ?
        """,
        (user_id,)
    )

    total = cursor.fetchone()[0]

    connection.close()

    await message.answer(
        "👤 <b>ПРОФИЛЬ</b>\n\n"
        f"🆔 Telegram ID: <code>{user_id}</code>\n\n"
        f"⭐ Уровень: <b>{user['level']}</b>\n"
        f"🏆 XP: <b>{user['xp']}</b>\n"
        f"🔥 Текущая серия: <b>{user['current_streak']}</b>\n"
        f"🏅 Лучшая серия: <b>{user['best_streak']}</b>\n"
        f"✅ Выполнено: <b>{total}</b>",
        parse_mode="HTML"
    )


# ============================================================
# НАПОМИНАНИЯ
# ============================================================

async def check_reminders():

    now = datetime.now(MOSCOW_TZ)

    current_time = now.strftime("%H:%M")

    today = now.date().isoformat()

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute(
        """
        SELECT *
        FROM habits
        WHERE active = 1
        AND reminder_time = ?
        """,
        (current_time,)
    )

    habits = cursor.fetchall()

    connection.close()

    for habit in habits:

        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute(
            """
            SELECT id
            FROM completions
            WHERE habit_id = ?
            AND completion_date = ?
            """,
            (
                habit["id"],
                today
            )
        )

        completed = cursor.fetchone() is not None

        connection.close()

        if completed:
            continue

        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✅ Выполнить",
                        callback_data=f"complete:{habit['id']}"
                    )
                ]
            ]
        )

        try:

            await bot.send_message(
                habit["user_id"],
                "⏰ <b>НАПОМИНАНИЕ!</b>\n\n"
                f"{habit['emoji']} <b>{habit['name']}</b>\n\n"
                f"🕐 {habit['reminder_time']} МСК",
                reply_markup=keyboard,
                parse_mode="HTML"
            )

        except Exception as error:

            print(
                f"Ошибка отправки напоминания "
                f"пользователю {habit['user_id']}: {error}"
            )


# ============================================================
# ЗАПУСК
# ============================================================

async def main():

    print("🌿 Habit Bot запускается...")

    init_db()

    scheduler.add_job(
        check_reminders,
        "interval",
        minutes=1,
        id="habit_reminders",
        replace_existing=True
    )

    scheduler.start()

    print("✅ Планировщик запущен.")
    print("🇷🇺 Время: Europe/Moscow")
    print("🤖 Бот запущен.")

    try:

        await dp.start_polling(bot)

    finally:

        scheduler.shutdown()

        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())