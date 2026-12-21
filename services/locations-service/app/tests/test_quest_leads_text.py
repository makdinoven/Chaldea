"""FEAT-249 task #7 — the pure lead text module `quest_leads_text` (§3.4): gendered first-person records, NPC
pronouns, nominative-safe templates, status notes, fallbacks, and never a quest title."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import quest_leads_text as lt  # noqa: E402

LOC, NPC_NAME, BOARD = "Порт Эйдора", "Ричард ан Аталлэ", "Объявления"


def _text(**kw):
    data = dict(source=lt.SOURCE_SEEN, status=lt.STATUS_READY, kind=lt.KIND_NPC, character_sex="female",
                npc_sex="male", npc_name=NPC_NAME, location_name=LOC, board_name=None)
    data.update(kw)
    return lt.lead_text(**data)


class TestGender:

    def test_female_seen_ready(self):
        text = _text()
        assert text.startswith("Порт Эйдора. Заглянула сюда и приметила: Ричард ан Аталлэ — похоже, у него")
        assert "Заглянул " not in text

    def test_male_seen_ready(self):
        text = _text(character_sex="male")
        assert "Заглянул сюда и приметил: " in text
        assert "Заглянула" not in text

    @pytest.mark.parametrize("sex", ["genderless", None, "", "robot", "<script>"])
    def test_neutral_avoids_gendered_verbs(self, sex):
        text = _text(character_sex=sex)
        assert "Мне довелось заглянуть сюда" in text
        for verb in ("Заглянул ", "Заглянула ", "приметил", "приметила"):
            assert verb not in text

    @pytest.mark.parametrize("npc_sex,pronoun", [("male", "у него"), ("female", "у неё"),
                                                 ("genderless", "у этого жителя"), (None, "у этого жителя")])
    def test_npc_pronoun_follows_npc_sex(self, npc_sex, pronoun):
        assert pronoun in _text(npc_sex=npc_sex)

    @pytest.mark.parametrize("sex,taken,missed", [("male", "→ взялся", "опоздал"),
                                                  ("female", "→ взялась", "опоздала"),
                                                  ("genderless", "→ взято", "опоздание"),
                                                  (None, "→ взято", "опоздание")])
    def test_status_notes(self, sex, taken, missed):
        assert lt.status_note(lt.STATUS_TAKEN, sex) == taken
        assert lt.status_note(lt.STATUS_MISSED, sex) == missed
        assert lt.status_note(lt.STATUS_READY, sex) is None
        assert lt.status_note(lt.STATUS_EARLY, sex) is None


class TestTemplates:

    def test_early_says_too_early_without_offer_wording(self):
        text = _text(status=lt.STATUS_EARLY)
        assert "Ричард ан Аталлэ ищет людей, но мне, похоже, рано." in text
        assert "есть дело" not in text

    @pytest.mark.parametrize("status", [lt.STATUS_TAKEN, lt.STATUS_DONE, lt.STATUS_FAILED, lt.STATUS_MISSED])
    def test_taken_and_missed_keep_the_memory_text(self, status):
        assert _text(status=status) == _text(status=lt.STATUS_READY)

    def test_find(self):
        assert _text(source=lt.SOURCE_FIND, kind=lt.KIND_PLACE, character_sex="female") == \
            "Порт Эйдора — проходила мимо, и мне там что-то показалось."
        assert _text(source=lt.SOURCE_FIND, kind=lt.KIND_PLACE, character_sex=None) == \
            "Порт Эйдора — мне там что-то показалось."
        assert "рано" in _text(source=lt.SOURCE_FIND, kind=lt.KIND_PLACE, status=lt.STATUS_EARLY)

    def test_unlock_npc(self):
        assert _text(source=lt.SOURCE_UNLOCK) == "Весть: Ричард ан Аталлэ (Порт Эйдора) ждёт меня с новым делом."

    def test_board(self):
        assert _text(kind=lt.KIND_BOARD, npc_name=None, board_name=BOARD) == \
            "Порт Эйдора, доска «Объявления» — там висит что-то для меня."
        assert _text(kind=lt.KIND_BOARD, source=lt.SOURCE_UNLOCK, board_name=BOARD).startswith("Весть: Порт Эйдора")
        assert "рано" in _text(kind=lt.KIND_BOARD, status=lt.STATUS_EARLY, board_name=BOARD)

    def test_fallbacks_for_missing_names(self):
        text = _text(npc_name=None, location_name=None)
        assert text.startswith(lt.FALLBACK_LOCATION + ".")
        assert lt.FALLBACK_NPC in text
        assert lt.FALLBACK_BOARD in _text(kind=lt.KIND_BOARD, board_name=None)

    def test_names_only_in_nominative_safe_positions(self):
        # the NPC name is right after a colon / at the start of a parenthesis-free clause, never after «у» / «к»
        for kw in ({}, {"status": lt.STATUS_EARLY}, {"character_sex": "male"}, {"character_sex": None}):
            text = _text(**kw)
            assert f": {NPC_NAME} " in text
            assert f"у {NPC_NAME}" not in text and f"к {NPC_NAME}" not in text

    @pytest.mark.parametrize("source", [lt.SOURCE_SEEN, lt.SOURCE_FIND, lt.SOURCE_UNLOCK, lt.SOURCE_RUMOUR,
                                        lt.SOURCE_LETTER, lt.SOURCE_AFTER_QUEST])
    @pytest.mark.parametrize("kind", [lt.KIND_NPC, lt.KIND_BOARD, lt.KIND_PLACE])
    @pytest.mark.parametrize("status", [lt.STATUS_READY, lt.STATUS_EARLY, lt.STATUS_TAKEN, lt.STATUS_MISSED])
    def test_every_combination_renders(self, source, kind, status):
        text = _text(source=source, kind=kind, status=status, board_name=BOARD)
        assert text and "{" not in text and "}" not in text


class TestSecurity:

    def test_user_strings_are_inserted_verbatim(self):
        # names come from the DB; the frontend renders them as text (React escapes) — no transformation here
        xss = "<img src=x onerror=alert(1)>"
        text = _text(npc_name=xss, location_name="'; DROP TABLE quests; --")
        assert xss in text and "'; DROP TABLE quests; --" in text

    def test_format_braces_in_names_are_not_interpreted(self):
        text = _text(npc_name="{loc}{npc}", location_name="{pron}")
        assert "{loc}{npc}" in text and text.startswith("{pron}.")

    def test_no_quest_title_parameter(self):
        import inspect
        params = set(inspect.signature(lt.lead_text).parameters)
        assert not params & {"title", "quest_title", "description", "objectives"}


# ═══════════════════════════════════════════════════════════════ variety (owner requirement 2026-12-19)

import re  # noqa: E402
import string  # noqa: E402

_GENDERS = (lt.SEX_MALE, lt.SEX_FEMALE, lt.NEUTRAL)
_PLACEHOLDERS = {"loc", "npc", "pron", "board", "where", "who", "target", "title"}
_HINT_KEYS = ("hint_a", "hint_a_early", "hint_b", "hint_b_early")
_TEXT_POOLS = {k: v for k, v in lt.ALL_POOLS.items() if not k.startswith("note_")}
_ALL_VARIANTS = [v for pool in lt.ALL_POOLS.values() for v in pool] + \
    [v for pool in lt._SEEN_NPC_ROLE.values() for v in pool] + \
    [v for pool in lt.CHANGE_NOTES.values() for v in pool]
# every (source, kind, status) the journal renders, with the pool it must draw from
_COMBOS = [
    (lt.SOURCE_SEEN, lt.KIND_NPC, lt.STATUS_READY, "seen_npc"),
    (lt.SOURCE_SEEN, lt.KIND_NPC, lt.STATUS_EARLY, "seen_npc_early"),
    (lt.SOURCE_SEEN, lt.KIND_BOARD, lt.STATUS_READY, "board"),
    (lt.SOURCE_SEEN, lt.KIND_BOARD, lt.STATUS_EARLY, "board_early"),
    (lt.SOURCE_FIND, lt.KIND_PLACE, lt.STATUS_READY, "find"),
    (lt.SOURCE_FIND, lt.KIND_PLACE, lt.STATUS_EARLY, "find_early"),
    (lt.SOURCE_UNLOCK, lt.KIND_NPC, lt.STATUS_READY, "unlock_npc"),
    (lt.SOURCE_UNLOCK, lt.KIND_NPC, lt.STATUS_EARLY, "unlock_npc_early"),
    (lt.SOURCE_UNLOCK, lt.KIND_BOARD, lt.STATUS_READY, "unlock_board"),
    (lt.SOURCE_UNLOCK, lt.KIND_BOARD, lt.STATUS_EARLY, "unlock_board_early"),
]
# gendered first-person past-tense verbs used by the pools (male form -> female form)
_GENDERED = {
    "прочитал": "прочитала", "вскрыл": "вскрыла",  # stage 3 letter change notes
    "Заглянул": "Заглянула", "приметил": "приметила", "разговорился": "разговорилась", "стоял": "стояла",
    "заметил": "заметила", "Запомнил": "Запомнила", "услышал": "услышала", "Приметил": "Приметила",
    "Задержался": "Задержалась", "нашёл": "нашла", "Заметил": "Заметила", "Прочёл": "Прочла",
    "отложил": "отложила", "Постоял": "Постояла", "почитал": "почитала", "проходил": "проходила",
    "прошёл": "прошла", "Присмотрелся": "Присмотрелась", "решил": "решила", "почувствовал": "почувствовала",
    "Получил": "Получила", "Узнал": "Узнала", "Отложил": "Отложила", "взялся": "взялась", "взял": "взяла",
    "договорился": "договорилась", "опоздал": "опоздала", "успел": "успела", "упустил": "упустила",
    "прозевал": "прозевала",
    "справился": "справилась", "довёл": "довела", "выполнил": "выполнила", "разобрался": "разобралась",
    "провалил": "провалила", "смог": "смогла",
    "собрался": "собралась", "Попрощался": "Попрощалась",
    # source 7 / change notes
    "видел": "видела", "Спросил": "Спросила", "Услышал": "Услышала", "увидел": "увидела", "дорос": "доросла", "узнал": "узнала",
    # stage 3: letters / after-quest hints
    "Распечатал": "Распечатала", "Закончил": "Закончила", "Сдал": "Сдала", "получил": "получила",
}


def _variants_of(pool_key, sex="female", npc_role=None, n=400, **kw):
    source, kind, status, _ = next(c for c in _COMBOS if c[3] == pool_key)
    return {_text(source=source, kind=kind, status=status, character_sex=sex, board_name=BOARD, npc_role=npc_role,
                  character_id=cid, quest_id=1000 + cid, **kw) for cid in range(n)}


class TestVariety:

    @pytest.mark.parametrize("key", sorted(lt.ALL_POOLS))
    def test_every_pool_has_at_least_eight_distinct_variants(self, key):  # source 7's four pools included
        pool = lt.ALL_POOLS[key]
        assert len(pool) >= lt.MIN_VARIANTS == 8
        for g in _GENDERS:
            assert len({v[g] for v in pool}) == len(pool), f"{key}/{g}: duplicate wording"

    def test_every_variant_has_all_three_forms_and_only_known_placeholders(self):
        for v in _ALL_VARIANTS:
            assert set(v) == set(_GENDERS) and all(v[g].strip() for g in _GENDERS)
            for g in _GENDERS:
                fields = {f for _, f, _, _ in string.Formatter().parse(v[g]) if f is not None}
                assert fields <= _PLACEHOLDERS, v[g]

    @pytest.mark.parametrize("source,kind,status,key", _COMBOS)
    def test_each_combination_draws_from_its_own_pool(self, source, kind, status, key):
        allowed = {v["female"].format(loc=LOC, npc=NPC_NAME, pron="него", board=f"доска «{BOARD}»")
                   for v in lt.ALL_POOLS[key]}
        assert _variants_of(key) == allowed  # 400 leads reach every variant, and nothing else

    @pytest.mark.parametrize("status,key", [(lt.STATUS_TAKEN, "note_taken"), (lt.STATUS_DONE, "note_done"),
                                            (lt.STATUS_FAILED, "note_failed"), (lt.STATUS_MISSED, "note_missed")])
    def test_status_notes_spread_over_the_pool(self, status, key):
        notes = {lt.status_note(status, "male", character_id=c, quest_id=7) for c in range(300)}
        assert notes == {v["male"] for v in lt.ALL_POOLS[key]}

    def test_deterministic_for_the_same_lead(self):
        kw = dict(character_id=761, quest_id=9116)
        first = _text(**kw)
        assert all(_text(**kw) == first for _ in range(20))
        assert lt.status_note(lt.STATUS_TAKEN, "female", **kw) == lt.status_note(lt.STATUS_TAKEN, "female", **kw)
        # the index is a CRC32, not Python's per-process salted hash()
        assert lt.variant_index(761, 9116, "seen", 8) == __import__("zlib").crc32(b"761:9116:seen") % 8

    def test_choice_does_not_depend_on_gender_or_names(self):
        # switching the character's sex or renaming the NPC keeps the same variant (only the forms change)
        idx = lt.variant_index(5, 42, lt.SOURCE_SEEN, len(lt.ALL_POOLS["seen_npc"]))
        pool = lt.ALL_POOLS["seen_npc"]
        for g, sex in ((lt.SEX_MALE, "male"), (lt.SEX_FEMALE, "female"), (lt.NEUTRAL, None)):
            assert _text(character_sex=sex, character_id=5, quest_id=42, npc_name="Икс") == \
                pool[idx][g].format(loc=LOC, npc="Икс", pron="него", board="")

    def test_neighbouring_leads_usually_differ(self):
        # one character, a list of 20 leads of the same kind: most wordings differ
        texts = [_text(character_id=761, quest_id=q) for q in range(9100, 9120)]
        assert len(set(texts)) >= 7
        # and the same quest seen by different characters is not always worded the same
        assert len({_text(character_id=c, quest_id=9116) for c in range(700, 720)}) >= 7

    def test_without_ids_the_first_variant(self):
        assert _text() == lt.ALL_POOLS["seen_npc"][0]["female"].format(loc=LOC, npc=NPC_NAME, pron="него", board="")
        assert lt.variant_index(None, 1, "seen", 8) == 0 and lt.variant_index(1, None, "seen", 8) == 0

    @pytest.mark.parametrize("role,group", [("guard", "guard"), ("merchant", "merchant"), ("auctioneer", "merchant"),
                                            ("ruler", "noble"), ("king", "noble"), ("sage", "sage"),
                                            ("priest", "priest"), ("healer", "priest"), ("blacksmith", "smith"),
                                            ("mercenary", "mercenary"), ("hunter", "mercenary"), ("bard", "bard")])
    def test_role_flavour_is_added_to_the_general_pool(self, role, group):
        seen = _variants_of("seen_npc", npc_role=role, n=600)
        fmt = dict(loc=LOC, npc=NPC_NAME, pron="него", board="")
        general = {v["female"].format(**fmt) for v in lt.ALL_POOLS["seen_npc"]}
        flavour = {v["female"].format(**fmt) for v in lt._SEEN_NPC_ROLE[group]}
        assert seen == general | flavour

    @pytest.mark.parametrize("role", [None, "", "mob", "wanderer", "teleport_master", "<script>"])
    def test_roles_without_a_pool_use_the_general_one(self, role):
        assert _variants_of("seen_npc", npc_role=role) == _variants_of("seen_npc")

    def test_role_flavour_only_for_seen_ready(self):
        for key in ("seen_npc_early", "unlock_npc", "unlock_npc_early"):
            assert _variants_of(key, npc_role="guard") == _variants_of(key)

    @pytest.mark.parametrize("sex", ["male", "female", "genderless"])
    def test_gender_forms_are_consistent(self, sex):
        g = lt.gender_key(sex)
        for v in _ALL_VARIANTS:
            text = v[g]
            words = set(re.findall(r"[А-Яа-яЁё]+", text))
            for male, female in _GENDERED.items():
                if g == lt.SEX_FEMALE:
                    assert male not in words, f"male verb in female form: {text}"
                elif g == lt.SEX_MALE:
                    assert female not in words, f"female verb in male form: {text}"
                else:
                    assert male not in words and female not in words, f"gendered verb in neutral form: {text}"

    def test_male_and_female_forms_mirror_each_other(self):
        # a female form is the male form with the listed verbs swapped (no other drift)
        for v in _ALL_VARIANTS:
            mirrored = v[lt.SEX_MALE]
            for male, female in sorted(_GENDERED.items(), key=lambda kv: -len(kv[0])):
                mirrored = re.sub(rf"(?<![А-Яа-яЁё]){male}(?![А-Яа-яЁё])", female, mirrored)
            assert mirrored == v[lt.SEX_FEMALE], v

    def test_npc_verbs_never_need_the_npc_gender(self):
        # NPC actions are in the present tense: no «{npc} …л» / «…ла» right after the name
        for v in _ALL_VARIANTS:
            for g in _GENDERS:
                assert not re.search(r"\{npc\},? [а-яё]+(л|ла)\b", v[g]), v[g]

    def test_names_stay_nominative_in_every_variant(self):
        bad = re.compile(r"(?<![А-Яа-яЁё])(у|к|от|для|с|о|об|в|на|при|по|за|из) \{(npc|loc|board|where|who|target)\}")
        for v in _ALL_VARIANTS:
            for g in _GENDERS:
                assert not bad.search(v[g]), v[g]

    def test_no_title_and_no_forbidden_words_anywhere(self):
        title = "Тайна старого маяка"
        for key, (source, kind, status, _k) in ((c[3], c) for c in _COMBOS):
            for cid in range(60):
                text = _text(source=source, kind=kind, status=status, character_id=cid, quest_id=cid * 7,
                             board_name=BOARD, npc_role="guard")
                assert title not in text
        forbidden = ("монет", "медяк", "золот", "серебрян", "Халде", "Chaldea", "герой", "путник", "искатель")
        for v in _ALL_VARIANTS:
            for g in _GENDERS:
                low = v[g].lower()
                assert not any(w.lower() in low for w in forbidden), v[g]


# ═══════════════════════════════════════════════════════════════ source 7 «подсказка из условия»

TITLE = "Тайна старого маяка"


def _hint(**kw):
    data = dict(where_known=True, status=lt.STATUS_READY, character_sex="female", seen_location="Холм Эха",
                seen_npc="Петя", target=lt.hint_target(npc_name="Марта", location_name="Порт Эйдора"),
                title=TITLE, character_id=761, quest_id=9116)
    data.update(kw)
    return lt.hint_text(**data)


class TestHintText:

    def test_variant_a_points_at_the_giver_and_never_names_the_title(self):
        for cid in range(80):
            for status in (lt.STATUS_READY, lt.STATUS_EARLY, lt.STATUS_TAKEN, lt.STATUS_MISSED):
                text = _hint(character_id=cid, status=status)
                assert TITLE not in text
                assert "Марта (Порт Эйдора)" in text

    def test_variant_b_names_the_title_and_says_where_is_unknown(self):
        texts = {_hint(where_known=False, character_id=cid) for cid in range(200)}
        assert len(texts) == len(lt.ALL_POOLS["hint_b"])
        for text in texts:
            assert f"«{TITLE}»" in text
            assert "Марта" not in text and "Порт Эйдора" not in text  # the giver is not revealed
            assert "Холм Эха" in text  # where the locked card was seen

    def test_title_only_in_variant_b(self):
        # every other pool has no {title}; variant A's pools neither
        for key, pool in lt.ALL_POOLS.items():
            for v in pool:
                for g in _GENDERS:
                    assert ("{title}" in v[g]) == key.startswith("hint_b"), (key, v[g])

    def test_board_target_and_board_seen(self):
        target = lt.hint_target(board_name="Доска старосты", location_name="Застава")
        assert target == "Застава, доска «Доска старосты»"
        text = _hint(seen_npc=None, target=target)
        assert lt.FALLBACK_BOARD in text and "Застава, доска «Доска старосты»" in text

    @pytest.mark.parametrize("key", _HINT_KEYS)
    def test_each_hint_state_spreads_over_its_pool(self, key):
        where_known = key.startswith("hint_a")
        status = lt.STATUS_EARLY if key.endswith("early") else lt.STATUS_READY
        texts = {_hint(where_known=where_known, status=status, character_id=c, quest_id=c * 3) for c in range(300)}
        assert len(texts) == len(lt.ALL_POOLS[key]) >= lt.MIN_VARIANTS

    def test_early_says_too_early(self):
        for cid in range(40):
            text = _hint(status=lt.STATUS_EARLY, character_id=cid)
            assert any(w in text for w in ("рано", "не по силам", "окрепну", "опыта", "подрасти", "дотянуться"))

    def test_deterministic_and_independent_of_other_sources(self):
        assert _hint() == _hint()
        assert lt.variant_index(761, 9116, lt.SOURCE_HINT, 8) == __import__("zlib").crc32(b"761:9116:hint") % 8

    @pytest.mark.parametrize("sex,form", [("male", "male"), ("female", "female"), (None, "neutral")])
    def test_gender_forms(self, sex, form):
        idx = lt.variant_index(761, 9116, lt.SOURCE_HINT, len(lt.ALL_POOLS["hint_b"]))
        expected = lt.ALL_POOLS["hint_b"][idx][form].format(where="Холм Эха", who="Петя", target="x", title=TITLE)
        assert _hint(where_known=False, character_sex=sex) == expected

    # review FEAT-249: the locked card and the required quest come from the same NPC
    @pytest.mark.parametrize("status,key", [(lt.STATUS_READY, "hint_a_same"), (lt.STATUS_EARLY, "hint_a_same_early")])
    def test_same_giver_names_the_npc_once(self, status, key):
        target = lt.hint_target(npc_name="Петя", location_name="Холм Эха")
        texts = {_hint(status=status, target=target, same_giver=True, npc_sex="male", character_id=c,
                       quest_id=c * 3) for c in range(300)}
        assert len(texts) == len(lt.ALL_POOLS[key]) >= lt.MIN_VARIANTS
        for text in texts:
            assert text.count("Петя") == 1, text
            assert target not in text and TITLE not in text
            if status == lt.STATUS_READY:
                assert "него" in text  # every ready wording refers back to the NPC

    @pytest.mark.parametrize("sex,pron", [("female", "неё"), ("genderless", "этого жителя"), (None, "этого жителя")])
    def test_same_giver_pronoun_follows_the_npc(self, sex, pron):
        for cid in range(40):
            assert pron in _hint(same_giver=True, npc_sex=sex, character_id=cid)

    def test_same_giver_ignored_for_variant_b_and_without_the_seen_npc(self):
        assert _hint(where_known=False, same_giver=True) == _hint(where_known=False)
        assert _hint(seen_npc=None, same_giver=True) == _hint(seen_npc=None)

    def test_fallbacks(self):
        text = lt.hint_text(where_known=False, status=lt.STATUS_READY)
        assert lt.FALLBACK_LOCATION in text and lt.FALLBACK_TITLE in text


class TestChangeNotes:

    @pytest.mark.parametrize("kind", ["knows", "where", "ready", "missed", lt.CHANGE_NOTE_LETTER])
    def test_every_change_kind_has_gendered_variants(self, kind):
        pool = lt.CHANGE_NOTES[kind]
        assert len(pool) >= 3
        notes = {lt.change_note(kind, "female", character_id=c, quest_id=1) for c in range(100)}
        assert notes == {v["female"] for v in pool}

    def test_examples_from_the_brief(self):
        assert "узнала, где взять" in {v["female"] for v in lt.CHANGE_NOTES["where"]}
        assert "теперь можно взяться" in {v["female"] for v in lt.CHANGE_NOTES["ready"]}
        assert "опоздала" in {v["female"] for v in lt.CHANGE_NOTES["missed"]}

    @pytest.mark.parametrize("kind", [None, "", "new", "taken", "<script>"])
    def test_no_note_for_new_or_unknown(self, kind):
        assert lt.change_note(kind, "female", character_id=1, quest_id=1) is None
