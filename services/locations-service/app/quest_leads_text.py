"""FEAT-249 §3.4 — the text of a quest lead («Зацепки»), rendered at read time.

Pure functions, no DB access. A record is written in the first person, in the character's grammatical gender
(``male`` / ``female``; ``genderless`` or unknown -> the neutral variant that avoids gendered past-tense verbs).
The NPC's pronoun follows the NPC's sex; NPC verbs are always in the present tense, so they never need the
NPC's gender.

**Never the quest title, description or objectives** — only who, where and a hint. Variants also never invent
plot details (no «пропажа», «руда», «дорога»): the hint must fit any quest.

Names are stored in the nominative only, so every template uses a name in a nominative-safe position: at the
start of a sentence, after a colon or a dash, inside a parenthesis, or as the subject after «что».

Variety (owner requirement 2026-12-19): every source × state has at least `MIN_VARIANTS` wordings. The choice
is deterministic — a stable hash of (character_id, quest_id, source) — so one lead reads the same on every
render, and neighbouring leads usually differ. An NPC «seen» lead also draws from a small pool for the NPC's
role (guard, merchant, noble, …) when the role is known; the role comes from the same `characters` row the
journal already reads, so it costs no extra query. Calls without ids (old callers, tests) get variant 0.
"""

import zlib
from typing import Dict, Optional, Sequence, Tuple

SEX_MALE = "male"
SEX_FEMALE = "female"
NEUTRAL = "neutral"

KIND_NPC = "npc"
KIND_BOARD = "board"
KIND_PLACE = "place"

SOURCE_SEEN = "seen"
SOURCE_FIND = "find"
SOURCE_UNLOCK = "unlock"
SOURCE_RUMOUR = "rumour"            # stage 2
SOURCE_LETTER = "letter"            # stage 3
SOURCE_AFTER_QUEST = "after_quest"  # stage 3
SOURCE_HINT = "hint"                # source 7: the «Нужно: задание «X»» line of a locked card

STATUS_READY = "ready"
STATUS_EARLY = "early"
STATUS_TAKEN = "taken"
STATUS_MISSED = "missed"

FALLBACK_NPC = "Кто-то из местных"
FALLBACK_LOCATION = "Где-то по дороге"
FALLBACK_BOARD = "доска объявлений"
FALLBACK_TITLE = "другое задание"

MIN_VARIANTS = 8

NPC_PRONOUN = {SEX_MALE: "него", SEX_FEMALE: "неё", NEUTRAL: "этого жителя"}

# A variant is a {male, female, neutral} triple; placeholders: {loc} {npc} {pron} {board}
# (source 7 «hint» pools: {where} {who} {target} {title} — see `hint_text`)
Variant = Dict[str, str]


def _v(male: str, female: Optional[str] = None, neutral: Optional[str] = None) -> Variant:
    """A variant; `female` / `neutral` default to the previous form (for lines with no gendered verb)."""
    female = male if female is None else female
    return {SEX_MALE: male, SEX_FEMALE: female, NEUTRAL: female if neutral is None else neutral}


# --- an NPC the character saw in a location (source 1) -----------------------------------------------------
_SEEN_NPC: Tuple[Variant, ...] = (
    _v("{loc}. Заглянул сюда и приметил: {npc} — похоже, у {pron} есть дело для кого-то вроде меня.",
       "{loc}. Заглянула сюда и приметила: {npc} — похоже, у {pron} есть дело для кого-то вроде меня.",
       "{loc}. Мне довелось заглянуть сюда: {npc} — похоже, у {pron} есть дело для кого-то вроде меня."),
    _v("{loc}. {npc} всё поглядывает на дверь, будто ждёт подходящего человека. Может, меня."),
    _v("{loc}: разговорился с местными — {npc} ищет, кому поручить дело.",
       "{loc}: разговорилась с местными — {npc} ищет, кому поручить дело.",
       "{loc}: местные говорят, что {npc} ищет, кому поручить дело."),
    _v("{loc}. Пока стоял тут, заметил: {npc} к кому-то присматривается. Стоит подойти.",
       "{loc}. Пока стояла тут, заметила: {npc} к кому-то присматривается. Стоит подойти.",
       "{loc}. Отсюда хорошо видно: {npc} к кому-то присматривается. Стоит подойти."),
    _v("{loc}. {npc}, судя по лицу, с делом, которое не терпит. Надо спросить."),
    _v("Запомнил на будущее: {loc}, {npc}. У {pron} найдётся работа.",
       "Запомнила на будущее: {loc}, {npc}. У {pron} найдётся работа.",
       "На заметку: {loc}, {npc}. У {pron} найдётся работа."),
    _v("{loc}. {npc} ловит мой взгляд и кивает: мол, подойди, есть разговор."),
    _v("{loc}. Краем уха услышал: {npc} кого-то ищет для дела. Почему бы и не мне взяться.",
       "{loc}. Краем уха услышала: {npc} кого-то ищет для дела. Почему бы и не мне взяться.",
       "{loc}. Краем уха: {npc} кого-то ищет для дела. Почему бы и не мне взяться."),
)

_SEEN_NPC_EARLY: Tuple[Variant, ...] = (
    _v("{loc}. Заглянул сюда: {npc} ищет людей, но мне, похоже, рано.",
       "{loc}. Заглянула сюда: {npc} ищет людей, но мне, похоже, рано.",
       "{loc}. Мне довелось заглянуть сюда: {npc} ищет людей, но мне, похоже, рано."),
    _v("{loc}. {npc} ищет людей покрепче. Мне пока не по плечу — вернусь позже."),
    _v("{loc}. {npc} меряет меня взглядом и качает головой: рано."),
    _v("{loc}. Приметил: {npc} кого-то ищет, но мне бы сперва набраться опыта.",
       "{loc}. Приметила: {npc} кого-то ищет, но мне бы сперва набраться опыта.",
       "{loc}. На заметку: {npc} кого-то ищет, но мне бы сперва набраться опыта."),
    _v("{loc}. Дело тут есть — {npc} ищет помощника, — только мне ещё рано."),
    _v("{loc}. Запомнил: {npc}. Вернусь, когда окрепну.",
       "{loc}. Запомнила: {npc}. Вернусь, когда окрепну.",
       "{loc}. На будущее: {npc}. Вернусь, когда окрепну."),
    _v("{loc}. {npc} с кем-то толкует о деле — мне такое пока не по силам."),
    _v("{loc}. {npc} даже слушать не хочет: мол, приходи, когда наберёшься опыта."),
)

# Role flavour for the «seen, ready» NPC lead: added to the general pool, never replacing it.
_ROLE_GROUP = {
    "guard": "guard",
    "merchant": "merchant", "auctioneer": "merchant",
    "ruler": "noble", "king": "noble",
    "sage": "sage", "alchemist": "sage",
    "priest": "priest", "healer": "priest",
    "blacksmith": "smith",
    "mercenary": "mercenary", "hunter": "mercenary",
    "bard": "bard",
}
_SEEN_NPC_ROLE: Dict[str, Tuple[Variant, ...]] = {
    "guard": (
        _v("{loc}. {npc} стоит на посту и смотрит на меня дольше, чем положено. Похоже, у стражи есть дело."),
        _v("{loc}: {npc} из стражи ищет надёжные руки — служивым самим не разорваться."),
        _v("{loc}. {npc} отрывается от караула и подзывает меня жестом. Разговор, видно, служебный."),
    ),
    "merchant": (
        _v("{loc}. {npc} пересчитывает марки и косится на дорогу — видно, нужен кто-то для поручения."),
        _v("{loc}. {npc} торгуется вполголоса и между делом спрашивает, не ищу ли я работу."),
        _v("{loc}. У прилавка разговорился: {npc} не прочь кого-нибудь нанять.",
           "{loc}. У прилавка разговорилась: {npc} не прочь кого-нибудь нанять.",
           "{loc}. У прилавка выяснилось: {npc} не прочь кого-нибудь нанять."),
    ),
    "noble": (
        _v("{loc}. {npc} держит при себе писаря и, судя по всему, ищет человека для щекотливого дела."),
        _v("{loc}: говорят, что {npc} нуждается в ком-то со стороны. Скитальцы как раз со стороны."),
        _v("{loc}. Сюда не пускают кого попало, но {npc}, похоже, ради дела сделает исключение."),
    ),
    "sage": (
        _v("{loc}. {npc} поднимает глаза от толстой книги: есть вопрос, на который нужен человек с ногами."),
        _v("{loc}. Между стопками бумаг: {npc} — похоже, нужен кто-то, кто не сидит на месте."),
        _v("{loc}. {npc} бормочет над записями и, кажется, ищет, кому бы доверить поручение."),
    ),
    "priest": (
        _v("{loc}. {npc} провожает взглядом каждого входящего, будто ждёт, кто откликнется на просьбу."),
        _v("{loc}. {npc} говорит тихо, но просьба в голосе слышна. Стоит подойти."),
        _v("{loc}: у {pron} ({npc}) забота, о которой не говорят вслух. Может, найдётся и для меня."),
    ),
    "smith": (
        _v("{loc}. {npc} отставляет молот и вытирает руки — разговор, похоже, будет о деле."),
        _v("{loc}. Между ударами молота {npc} успевает сказать, что нужны лишние руки."),
        _v("{loc}. {npc} мрачно оглядывает кузню — кому-то явно не хватает рук."),
    ),
    "mercenary": (
        _v("{loc}. {npc} точит клинок и прикидывает, кого бы взять в долю."),
        _v("{loc}. {npc} молча кивает на свободное место рядом. Разговор будет о работе."),
        _v("{loc}: {npc} ищет напарника на одно дело. Расспрошу подробнее."),
    ),
    "bard": (
        _v("{loc}. {npc} обрывает песню на полуслове, заметив меня. Есть разговор."),
        _v("{loc}. Между куплетами {npc} успевает шепнуть, что ищет помощника."),
        _v("{loc}. {npc} настраивает струны и посматривает на меня, будто песня без меня не сложится."),
    ),
}

# --- a notice board (source 1 / 6) ---------------------------------------------------------------------------
_BOARD: Tuple[Variant, ...] = (
    _v("{loc}, {board} — там висит что-то для меня."),
    _v("{loc}, {board}: среди записок есть одна по моей части."),
    _v("{loc}, {board}. Задержался там и нашёл записку, на которую стоит откликнуться.",
       "{loc}, {board}. Задержалась там и нашла записку, на которую стоит откликнуться.",
       "{loc}, {board}. Там есть записка, на которую стоит откликнуться."),
    _v("{loc}, {board}: свежий лист, бумага ещё не выгорела. Похоже, работа как раз для меня."),
    _v("Заметил: {loc}, {board} — одно объявление будто для меня писано.",
       "Заметила: {loc}, {board} — одно объявление будто для меня писано.",
       "На заметку: {loc}, {board} — одно объявление будто для меня писано."),
    _v("{loc}, {board} — кто-то ищет помощи, и это по мне."),
    _v("Запомнил: {loc}, {board}. Там ждёт работа.",
       "Запомнила: {loc}, {board}. Там ждёт работа.",
       "На будущее: {loc}, {board}. Там ждёт работа."),
    _v("{loc}, {board}. Записка прибита наспех, в два гвоздя. Кому-то срочно нужны руки."),
)

_BOARD_EARLY: Tuple[Variant, ...] = (
    _v("{loc}, {board} — там висит что-то, но мне, похоже, рано."),
    _v("{loc}, {board}: есть объявление, но мне пока не по силам."),
    _v("{loc}, {board}. Прочёл записку и отложил на потом — рано.",
       "{loc}, {board}. Прочла записку и отложила на потом — рано.",
       "{loc}, {board}. Записка там есть, но её лучше отложить на потом — рано."),
    _v("{loc}, {board} — работа есть, только ждут кого-то опытнее. Пока."),
    _v("Запомнил: {loc}, {board}. Вернусь, когда окрепну.",
       "Запомнила: {loc}, {board}. Вернусь, когда окрепну.",
       "На будущее: {loc}, {board}. Вернусь, когда окрепну."),
    _v("{loc}, {board}: требуют людей бывалых. Мне туда рано."),
    _v("{loc}, {board}. Одна записка зацепила, но браться за такое мне ещё рано."),
    _v("{loc}, {board}. Постоял, почитал — не моё пока.",
       "{loc}, {board}. Постояла, почитала — не моё пока.",
       "{loc}, {board}. Почитать стоило, но это пока не моё."),
)

# --- a place / discovery («Пройти мимо», «Вы что-то заметили») -----------------------------------------------
_FIND: Tuple[Variant, ...] = (
    _v("{loc} — проходил мимо, и мне там что-то показалось.",
       "{loc} — проходила мимо, и мне там что-то показалось.",
       "{loc} — мне там что-то показалось."),
    _v("{loc} — заметил там следы, которые стоит рассмотреть получше.",
       "{loc} — заметила там следы, которые стоит рассмотреть получше.",
       "{loc} — там есть следы, которые стоит рассмотреть получше."),
    _v("{loc}. Мелочь, которая не даёт покоя: надо вернуться и посмотреть ещё раз."),
    _v("{loc} — прошёл мимо, но из головы не идёт.",
       "{loc} — прошла мимо, но из головы не идёт.",
       "{loc} — место из головы не идёт."),
    _v("{loc}. Там что-то лежит не на своём месте. Стоит разобраться."),
    _v("{loc} — мне там почудилось движение. Или показалось?"),
    _v("Запомнил место: {loc}. Там есть на что посмотреть.",
       "Запомнила место: {loc}. Там есть на что посмотреть.",
       "Место на заметку: {loc}. Там есть на что посмотреть."),
    _v("{loc}. Свежие следы, и ведут не туда, куда ходят обычно."),
)

_FIND_EARLY: Tuple[Variant, ...] = (
    _v("{loc} — проходил мимо, и мне там что-то показалось. Но, похоже, пока рано.",
       "{loc} — проходила мимо, и мне там что-то показалось. Но, похоже, пока рано.",
       "{loc} — мне там что-то показалось. Но, похоже, пока рано."),
    _v("{loc} — там что-то есть, но лезть туда мне пока рано."),
    _v("{loc}. Присмотрелся и решил не соваться: не по силам пока.",
       "{loc}. Присмотрелась и решила не соваться: не по силам пока.",
       "{loc}. Присмотреться стоило, но соваться пока не по силам."),
    _v("{loc} — следы, которые мне пока не по зубам."),
    _v("Запомнил место: {loc}. Вернусь, когда окрепну.",
       "Запомнила место: {loc}. Вернусь, когда окрепну.",
       "Место на будущее: {loc}. Вернусь, когда окрепну."),
    _v("{loc}. Любопытно, но опасно. Отложу до лучших времён."),
    _v("{loc} — проходил мимо и почувствовал: туда пока лучше не лезть.",
       "{loc} — проходила мимо и почувствовала: туда пока лучше не лезть.",
       "{loc} — чутьё подсказывает, что туда пока лучше не лезть."),
    _v("{loc}. Там что-то есть. Я вернусь — позже и подготовленнее."),
)

# --- «Доступно новое задание» notification (source 6) --------------------------------------------------------
_UNLOCK_NPC: Tuple[Variant, ...] = (
    _v("Весть: {npc} ({loc}) ждёт меня с новым делом."),
    _v("Получил весточку: {npc} ({loc}) хочет меня видеть.",
       "Получила весточку: {npc} ({loc}) хочет меня видеть.",
       "Пришла весточка: {npc} ({loc}) хочет меня видеть."),
    _v("{loc}. {npc} передаёт, что есть разговор. Похоже, по делу."),
    _v("Через знакомых: {npc} ({loc}) ищет именно меня."),
    _v("Мне шепнули: {npc} ({loc}) держит для меня работу."),
    _v("Новость: {npc} ({loc}) спрашивает обо мне. Пора наведаться."),
    _v("Слух дошёл: {loc}, {npc} — у {pron} новое дело для меня."),
    _v("Узнал: {npc} ({loc}) нуждается в помощи. Стоит заглянуть.",
       "Узнала: {npc} ({loc}) нуждается в помощи. Стоит заглянуть.",
       "Известие: {npc} ({loc}) нуждается в помощи. Стоит заглянуть."),
)

_UNLOCK_NPC_EARLY: Tuple[Variant, ...] = (
    _v("Весть: {npc} ({loc}) ищет людей для дела, но мне, похоже, пока рано."),
    _v("Получил весточку: {npc} ({loc}) ищет помощи, только мне ещё рано.",
       "Получила весточку: {npc} ({loc}) ищет помощи, только мне ещё рано.",
       "Пришла весточка: {npc} ({loc}) ищет помощи, только мне ещё рано."),
    _v("{loc}. {npc} передаёт, что есть дело, — но мне такое пока не по силам."),
    _v("Через знакомых: {npc} ({loc}) ищет людей бывалых. Мне бы набраться опыта."),
    _v("Мне шепнули: {npc} ({loc}) держит работу. Мне пока не по плечу."),
    _v("Новость: {npc} ({loc}) ищет помощника. Вернусь к этому, когда окрепну."),
    _v("Слух дошёл: {loc}, {npc} — дело есть, но пока не для меня."),
    _v("Узнал: {npc} ({loc}) ищет людей. Отложил до поры.",
       "Узнала: {npc} ({loc}) ищет людей. Отложила до поры.",
       "Известие: {npc} ({loc}) ищет людей. Это на потом."),
)

_UNLOCK_BOARD: Tuple[Variant, ...] = (
    _v("Весть: {loc}, {board} — там появилось что-то для меня."),
    _v("Получил весточку: {loc}, {board} — новое объявление по моей части.",
       "Получила весточку: {loc}, {board} — новое объявление по моей части.",
       "Пришла весточка: {loc}, {board} — новое объявление по моей части."),
    _v("Через знакомых: {loc}, {board} — свежая записка, и она как раз для меня."),
    _v("Мне шепнули: {loc}, {board}. Там новая работа."),
    _v("Новость: {loc}, {board} — повесили то, что стоит прочесть."),
    _v("Слух дошёл: {loc}, {board} — свежий лист, работа по мне."),
    _v("Узнал: {loc}, {board} — там ищут помощи.",
       "Узнала: {loc}, {board} — там ищут помощи.",
       "Известие: {loc}, {board} — там ищут помощи."),
    _v("{loc}, {board}: говорят, там новое объявление. Стоит заглянуть."),
)

_UNLOCK_BOARD_EARLY: Tuple[Variant, ...] = (
    _v("Весть: {loc}, {board} — там появилось что-то, но мне, похоже, рано."),
    _v("Получил весточку: {loc}, {board} — новое объявление, только мне ещё рано.",
       "Получила весточку: {loc}, {board} — новое объявление, только мне ещё рано.",
       "Пришла весточка: {loc}, {board} — новое объявление, только мне ещё рано."),
    _v("Через знакомых: {loc}, {board} — свежая записка, но мне пока не по силам."),
    _v("Мне шепнули: {loc}, {board}. Работа есть, мне пока не по плечу."),
    _v("Новость: {loc}, {board} — ищут людей бывалых. Мне рано."),
    _v("Слух дошёл: {loc}, {board} — дело есть, но пока не для меня."),
    _v("Узнал: {loc}, {board} — там новое объявление. Отложил до поры.",
       "Узнала: {loc}, {board} — там новое объявление. Отложила до поры.",
       "Известие: {loc}, {board} — там новое объявление. Это на потом."),
    _v("{loc}, {board}: говорят, там новое объявление. Вернусь, когда окрепну."),
)

# --- source 7: a locked card's «Нужно: задание «X»» line ----------------------------------------------------
# {where} = the location where the locked card was seen, {who} = who showed it (the NPC or «доска объявлений»),
# {target} = where the required quest is given («Петя (Холм Эха)» / «Холм Эха, доска «…»»), {title} = the required
# quest's title (variant B only — it is printed in the requirement line the player already saw).
# Variant A: the FEAT-245 «Где взять» hint is visible -> the lead points at the real giver.
_HINT_A: Tuple[Variant, ...] = (
    _v("{where}, {who}: видел там задание, но сначала надо в другое место — {target}.",
       "{where}, {who}: видела там задание, но сначала надо в другое место — {target}.",
       "{where}, {who}: там есть задание, но сначала надо в другое место — {target}."),
    _v("{where}, {who} — работа есть, только не с неё начинать. Начало тут: {target}."),
    _v("Приметил задание ({where}, {who}), но его не дадут, пока не побываю здесь: {target}.",
       "Приметила задание ({where}, {who}), но его не дадут, пока не побываю здесь: {target}.",
       "На заметку задание ({where}, {who}), но его не дадут, пока не побываю здесь: {target}."),
    _v("{where}, {who}: «сперва помоги другим» — и подсказали, кому: {target}."),
    _v("Узнал, с чего начать: {target}. Потом — назад: {where}, {who}.",
       "Узнала, с чего начать: {target}. Потом — назад: {where}, {who}.",
       "С чего начать: {target}. Потом — назад: {where}, {who}."),
    _v("{where}, {who}. Дело заперто на другое, ключ к нему — {target}."),
    _v("Запомнил цепочку: сначала {target}, потом {where}, {who}.",
       "Запомнила цепочку: сначала {target}, потом {where}, {who}.",
       "Цепочка на заметку: сначала {target}, потом {where}, {who}."),
    _v("{where}, {who} — туда рано, пока не сделано дело здесь: {target}."),
)
_HINT_A_EARLY: Tuple[Variant, ...] = (
    _v("{where}, {who}: видел там задание, но сначала надо в другое место — {target}. А туда мне пока рано.",
       "{where}, {who}: видела там задание, но сначала надо в другое место — {target}. А туда мне пока рано.",
       "{where}, {who}: там есть задание, но сначала надо в другое место — {target}. А туда мне пока рано."),
    _v("{where}, {who} — работа есть, начало у неё тут: {target}. Только мне и это пока не по силам."),
    _v("Приметил задание ({where}, {who}); начинать надо здесь: {target} — но мне ещё рано.",
       "Приметила задание ({where}, {who}); начинать надо здесь: {target} — но мне ещё рано.",
       "На заметку задание ({where}, {who}); начинать надо здесь: {target} — но мне ещё рано."),
    _v("{where}, {who}: сперва нужно дело тут — {target}. Вернусь, когда окрепну."),
    _v("Узнал, с чего начать: {target}. Но сперва мне бы набраться опыта.",
       "Узнала, с чего начать: {target}. Но сперва мне бы набраться опыта.",
       "С чего начать: {target}. Но сперва мне бы набраться опыта."),
    _v("{where}, {who}. Ключ к делу — {target}, а до него мне пока не дотянуться."),
    _v("Запомнил цепочку: сначала {target}, потом {where}, {who}. Для начала — подрасти.",
       "Запомнила цепочку: сначала {target}, потом {where}, {who}. Для начала — подрасти.",
       "Цепочка на заметку: сначала {target}, потом {where}, {who}. Для начала — подрасти."),
    _v("{where}, {who} — длинная дорога: сперва {target}, а мне и туда пока рано."),
)
# Variant A when the locked card and the required quest come from the SAME NPC: «подсказали, кому: Петя» after
# «Петя:» would read oddly, so these name the NPC once and refer back with {pron} («у него же»).
_HINT_A_SAME: Tuple[Variant, ...] = (
    _v("{where}, {who}: у {pron} есть работа посерьёзнее, но начинать велено с просьбы попроще — и она тоже у {pron}."),
    _v("{where}, {who} — за большое дело сразу не берут. Сперва другое поручение, и тоже у {pron}."),
    _v("Приметил задание ({where}, {who}), но сначала придётся выполнить для {pron} кое-что другое.",
       "Приметила задание ({where}, {who}), но сначала придётся выполнить для {pron} кое-что другое.",
       "На заметку задание ({where}, {who}): сначала придётся выполнить для {pron} кое-что другое."),
    _v("{where}, {who}: «сперва помоги с делом попроще» — и это дело у {pron} же."),
    _v("Узнал, с чего начать: {where}, {who}. У {pron} есть поручение попроще — с него и начну.",
       "Узнала, с чего начать: {where}, {who}. У {pron} есть поручение попроще — с него и начну.",
       "С чего начать: {where}, {who}. У {pron} есть поручение попроще — с него и начну."),
    _v("{where}, {who}. Одно дело заперто на другое, и ключ к нему — у {pron} же."),
    _v("Запомнил цепочку: {where}, {who} — сначала одно поручение, потом другое, оба у {pron}.",
       "Запомнила цепочку: {where}, {who} — сначала одно поручение, потом другое, оба у {pron}.",
       "Цепочка на заметку: {where}, {who} — сначала одно поручение, потом другое, оба у {pron}."),
    _v("{where}, {who}: доверие тут зарабатывают постепенно — начну с поручения попроще у {pron} же."),
)
_HINT_A_SAME_EARLY: Tuple[Variant, ...] = (
    _v("{where}, {who}: у {pron} есть работа посерьёзнее, а начинать надо с просьбы попроще у {pron} же. "
       "Только мне и это пока рано."),
    _v("{where}, {who} — за большое дело сразу не берут, сперва другое поручение у {pron}. Но и до него мне ещё "
       "расти."),
    _v("Приметил задание ({where}, {who}); сначала надо выполнить для {pron} кое-что другое — но мне ещё рано.",
       "Приметила задание ({where}, {who}); сначала надо выполнить для {pron} кое-что другое — но мне ещё рано.",
       "На заметку задание ({where}, {who}); сначала надо выполнить для {pron} кое-что другое — но мне ещё рано."),
    _v("{where}, {who}: «сперва помоги с делом попроще» — дело у {pron} же, но мне пока не по силам."),
    _v("Узнал, с чего начать: {where}, {who}, поручение попроще. Но сперва мне бы набраться опыта.",
       "Узнала, с чего начать: {where}, {who}, поручение попроще. Но сперва мне бы набраться опыта.",
       "С чего начать: {where}, {who}, поручение попроще. Но сперва мне бы набраться опыта."),
    _v("{where}, {who}. Ключ к делу — у {pron} же, а до него мне пока не дотянуться."),
    _v("Запомнил цепочку: {where}, {who} — сначала одно поручение, потом другое. Для начала — подрасти.",
       "Запомнила цепочку: {where}, {who} — сначала одно поручение, потом другое. Для начала — подрасти.",
       "Цепочка на заметку: {where}, {who} — сначала одно поручение, потом другое. Для начала — подрасти."),
    _v("{where}, {who} — длинная дорога, и начинается она тут же. Вернусь, когда окрепну."),
)
# Variant B: no visible «Где взять» (`hide_source_hint`, a dead / unplaced giver, a switched-off board) -> the
# title from the requirement line and «где — не знаю», filed where the locked card was seen.
_HINT_B: Tuple[Variant, ...] = (
    _v("{where}, {who}: нашёл работу, но сначала, говорят, надо сделать «{title}» — а где его взять, не знаю.",
       "{where}, {who}: нашла работу, но сначала, говорят, надо сделать «{title}» — а где его взять, не знаю.",
       "{where}, {who}: работа есть, но сначала, говорят, надо сделать «{title}» — а где его взять, не знаю."),
    _v("{where}, {who} — не возьмусь, пока нет «{title}». Где это искать, никто не сказал."),
    _v("Спросил про работу ({where}, {who}) — велели сперва закончить «{title}». Где его дают — вопрос.",
       "Спросила про работу ({where}, {who}) — велели сперва закончить «{title}». Где его дают — вопрос.",
       "Про работу ({where}, {who}) ответ один: сперва «{title}». Где его дают — вопрос."),
    _v("{where}, {who}: всё упирается в «{title}». Надо расспросить, кто такое даёт."),
    _v("Запомнил: «{title}» — без него работы ({where}, {who}) не будет. Где искать — пока не знаю.",
       "Запомнила: «{title}» — без него работы ({where}, {who}) не будет. Где искать — пока не знаю.",
       "На заметку: «{title}» — без него работы ({where}, {who}) не будет. Где искать — пока не знаю."),
    _v("«{title}» — с этого, похоже, всё начинается ({where}, {who}). Кто это даёт — загадка."),
    _v("{where}, {who}. Сначала «{title}», потом поговорим. Только где его искать?"),
    _v("Услышал название — «{title}». Пока его нет, работы ({where}, {who}) мне не видать.",
       "Услышала название — «{title}». Пока его нет, работы ({where}, {who}) мне не видать.",
       "Прозвучало название — «{title}». Пока его нет, работы ({where}, {who}) мне не видать."),
)
_HINT_B_EARLY: Tuple[Variant, ...] = (
    _v("{where}, {who}: нашёл работу, но сначала надо сделать «{title}» — а где его взять, не знаю. Да и рано мне пока.",
       "{where}, {who}: нашла работу, но сначала надо сделать «{title}» — а где его взять, не знаю. Да и рано мне пока.",
       "{where}, {who}: работа есть, но сначала надо сделать «{title}» — а где его взять, не знаю. Да и рано мне пока."),
    _v("{where}, {who} — не возьмусь, пока нет «{title}». А до него мне ещё расти."),
    _v("Спросил про работу ({where}, {who}) — велели сперва «{title}». Где его дают — вопрос, и мне пока рано.",
       "Спросила про работу ({where}, {who}) — велели сперва «{title}». Где его дают — вопрос, и мне пока рано.",
       "Про работу ({where}, {who}) ответ один: сперва «{title}». Где его дают — вопрос, и мне пока рано."),
    _v("{where}, {who}: всё упирается в «{title}», а мне такое пока не по силам."),
    _v("Запомнил: «{title}». Где искать — не знаю, да и рано пока.",
       "Запомнила: «{title}». Где искать — не знаю, да и рано пока.",
       "На заметку: «{title}». Где искать — не знаю, да и рано пока."),
    _v("«{title}» — с этого всё начинается ({where}, {who}). Но мне пока не по плечу."),
    _v("{where}, {who}. Сначала «{title}», только мне до него ещё далеко."),
    _v("Услышал название — «{title}». Вернусь к нему, когда окрепну.",
       "Услышала название — «{title}». Вернусь к нему, когда окрепну.",
       "Прозвучало название — «{title}». Вернусь к нему, когда окрепну."),
)

# --- status notes (taken / missed) ---------------------------------------------------------------------------
_NOTE_TAKEN: Tuple[Variant, ...] = (
    _v("→ взялся", "→ взялась", "→ взято"),
    _v("→ взялся за дело", "→ взялась за дело", "→ дело взято"),
    _v("→ иду"),
    _v("→ работаю над этим"),
    _v("→ уже в деле"),
    _v("→ взял на себя", "→ взяла на себя", "→ на мне"),
    _v("→ договорился", "→ договорилась", "→ договорённость есть"),
    _v("→ в работе"),
)
_NOTE_MISSED: Tuple[Variant, ...] = (
    _v("опоздал", "опоздала", "опоздание"),
    _v("не успел", "не успела", "не вышло успеть"),
    _v("упустил", "упустила", "упущено"),
    _v("поздно"),
    _v("мимо — опоздал", "мимо — опоздала", "мимо"),
    _v("дело ушло"),
    _v("прозевал", "прозевала", "прозевано"),
    _v("время вышло"),
)

# --- «что изменилось» under an unread record (a short line; `new` has none — the corner tag says it) ----------
CHANGE_NOTES: Dict[str, Tuple[Variant, ...]] = {
    "knows": (
        _v("увидел своими глазами", "увидела своими глазами", "теперь из первых рук"),
        _v("теперь знаю наверняка"),
        _v("подтвердилось"),
    ),
    "where": (
        _v("узнал, где взять", "узнала, где взять", "теперь известно, где взять"),
        _v("нашёл, откуда начинать", "нашла, откуда начинать", "нашлось, откуда начинать"),
        _v("теперь ясно, куда идти"),
    ),
    "ready": (
        _v("теперь можно взяться"),
        _v("дорос до этого", "доросла до этого", "теперь по силам"),
        _v("пора браться"),
    ),
    "missed": (
        _v("опоздал", "опоздала", "опоздание"),
        _v("не успел", "не успела", "не вышло успеть"),
        _v("упущено"),
    ),
}


# every pool the owner's «≥ 8 variants» rule covers (the tests walk this)
ALL_POOLS: Dict[str, Tuple[Variant, ...]] = {
    "seen_npc": _SEEN_NPC, "seen_npc_early": _SEEN_NPC_EARLY,
    "board": _BOARD, "board_early": _BOARD_EARLY,
    "find": _FIND, "find_early": _FIND_EARLY,
    "unlock_npc": _UNLOCK_NPC, "unlock_npc_early": _UNLOCK_NPC_EARLY,
    "unlock_board": _UNLOCK_BOARD, "unlock_board_early": _UNLOCK_BOARD_EARLY,
    "hint_a": _HINT_A, "hint_a_early": _HINT_A_EARLY, "hint_b": _HINT_B, "hint_b_early": _HINT_B_EARLY,
    "hint_a_same": _HINT_A_SAME, "hint_a_same_early": _HINT_A_SAME_EARLY,
    "note_taken": _NOTE_TAKEN, "note_missed": _NOTE_MISSED,
}


def gender_key(sex: Optional[str]) -> str:
    """`male` / `female`; anything else (genderless, NULL, garbage) -> neutral."""
    return sex if sex in (SEX_MALE, SEX_FEMALE) else NEUTRAL


def role_group(npc_role: Optional[str]) -> Optional[str]:
    """The flavour group of an NPC role (`ruler`/`king` -> `noble`, …); None for roles without a pool."""
    return _ROLE_GROUP.get(npc_role or "")


def variant_index(character_id: Optional[int], quest_id: Optional[int], source: Optional[str], size: int) -> int:
    """A stable pick in [0, size): CRC32 of «character:quest:source» (process-independent, unlike `hash()`).
    Without both ids -> 0 (the original wording)."""
    if size <= 0 or character_id is None or quest_id is None:
        return 0
    key = f"{int(character_id)}:{int(quest_id)}:{source or ''}".encode("utf-8")
    return zlib.crc32(key) % size


def _pick(pool: Sequence[Variant], g: str, character_id: Optional[int], quest_id: Optional[int],
          source: Optional[str]) -> str:
    return pool[variant_index(character_id, quest_id, source, len(pool))][g]


def _board_label(board_name: Optional[str]) -> str:
    return f"доска «{board_name}»" if board_name else FALLBACK_BOARD


def _pool_for(source: str, early: bool, kind: str, npc_role: Optional[str]) -> Sequence[Variant]:
    if kind == KIND_PLACE or source == SOURCE_FIND:
        return _FIND_EARLY if early else _FIND
    if kind == KIND_BOARD:
        if source == SOURCE_UNLOCK:
            return _UNLOCK_BOARD_EARLY if early else _UNLOCK_BOARD
        return _BOARD_EARLY if early else _BOARD
    if source == SOURCE_UNLOCK:
        return _UNLOCK_NPC_EARLY if early else _UNLOCK_NPC
    if early:
        return _SEEN_NPC_EARLY
    group = role_group(npc_role)
    return _SEEN_NPC + _SEEN_NPC_ROLE[group] if group else _SEEN_NPC


def lead_text(*, source: str, status: str, kind: str, character_sex: Optional[str] = None,
              npc_sex: Optional[str] = None, npc_name: Optional[str] = None,
              location_name: Optional[str] = None, board_name: Optional[str] = None,
              npc_role: Optional[str] = None, character_id: Optional[int] = None,
              quest_id: Optional[int] = None) -> str:
    """The first-person record of one lead. `status` early picks the «рано» wording; taken / missed keep the
    memory text (the status note is separate, see `status_note`). The wording is chosen by
    (character_id, quest_id, source)."""
    g = gender_key(character_sex)
    values = {
        "loc": location_name or FALLBACK_LOCATION,
        "npc": npc_name or FALLBACK_NPC,
        "pron": NPC_PRONOUN[gender_key(npc_sex)],
        "board": _board_label(board_name),
    }
    pool = _pool_for(source, status == STATUS_EARLY, kind, npc_role)
    return _pick(pool, g, character_id, quest_id, source).format(**values)


def hint_target(*, npc_name: Optional[str] = None, board_name: Optional[str] = None,
                location_name: Optional[str] = None) -> str:
    """Variant A's {target}: «Петя (Холм Эха)» for an NPC giver, «Холм Эха, доска «…»» for a board."""
    location = location_name or FALLBACK_LOCATION
    if npc_name:
        return f"{npc_name} ({location})"
    return f"{location}, {_board_label(board_name)}"


def hint_text(*, where_known: bool, status: str, character_sex: Optional[str] = None,
              seen_location: Optional[str] = None, seen_npc: Optional[str] = None,
              target: Optional[str] = None, title: Optional[str] = None,
              character_id: Optional[int] = None, quest_id: Optional[int] = None,
              same_giver: bool = False, npc_sex: Optional[str] = None) -> str:
    """Source 7 record. `where_known` (variant A, the FEAT-245 «Где взять» is visible) -> «… сначала — {target}»
    without the title; otherwise (variant B) the required quest's title and «где взять — не знаю». The title is
    allowed only here: the player already read it in the «Нужно: задание «X»» line. `same_giver` (variant A only):
    the NPC who showed the locked card also gives the required quest — the NPC is named once, then «у него же»
    (`npc_sex` picks the pronoun)."""
    g = gender_key(character_sex)
    early = status == STATUS_EARLY
    if where_known and same_giver and seen_npc:
        pool = _HINT_A_SAME_EARLY if early else _HINT_A_SAME
    elif where_known:
        pool = _HINT_A_EARLY if early else _HINT_A
    else:
        pool = _HINT_B_EARLY if early else _HINT_B
    values = {
        "where": seen_location or FALLBACK_LOCATION,
        "who": seen_npc or FALLBACK_BOARD,
        "target": target or FALLBACK_LOCATION,
        "title": (title or FALLBACK_TITLE) if not where_known else "",
        "pron": NPC_PRONOUN[gender_key(npc_sex)],
    }
    return _pick(pool, g, character_id, quest_id, SOURCE_HINT).format(**values)


def status_note(status: str, character_sex: Optional[str] = None, *, character_id: Optional[int] = None,
                quest_id: Optional[int] = None) -> Optional[str]:
    """«→ взялась» / «опоздала» (gendered, varied) for taken / missed; None otherwise."""
    g = gender_key(character_sex)
    if status == STATUS_TAKEN:
        return _pick(_NOTE_TAKEN, g, character_id, quest_id, STATUS_TAKEN)
    if status == STATUS_MISSED:
        return _pick(_NOTE_MISSED, g, character_id, quest_id, STATUS_MISSED)
    return None


def change_note(change_kind: Optional[str], character_sex: Optional[str] = None, *,
                character_id: Optional[int] = None, quest_id: Optional[int] = None) -> Optional[str]:
    """What changed in an unread record («узнала, где взять», «теперь можно взяться», «опоздала»); None for a new
    record or an unknown kind."""
    pool = CHANGE_NOTES.get(change_kind or "")
    if not pool:
        return None
    return _pick(pool, gender_key(character_sex), character_id, quest_id, f"change:{change_kind}")
