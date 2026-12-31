from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from .objectives import BattleGoals


VALID_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
DEFAULT_DUNGEON_PROFILE = "default_midrange"
NIGHTMARE_PROFILE = "aggro_nightmare"
TARGET_TYPES = {
    "none",
    "enemy_leader",
    "ally_leader",
    "enemy_follower",
    "ally_follower",
}
TARGET_SELECTORS = {
    "leftmost",
    "rightmost",
    "lowest_attack",
    "highest_attack",
    "lowest_defense",
    "highest_defense",
}


class BattleProfileError(ValueError):
    """卡牌注册表或用户对战策略配置无效。"""


def _reject_unknown(data: Mapping[str, Any], allowed: set[str], label: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise BattleProfileError(f"{label} 包含未知字段: {', '.join(unknown)}")


def _require_string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BattleProfileError(f"{label} 必须是非空字符串")
    return value.strip()


def _require_id(value: object, label: str) -> str:
    result = _require_string(value, label)
    if not VALID_ID.fullmatch(result):
        raise BattleProfileError(f"{label} 包含非法 ID: {result!r}")
    return result


def _require_int(value: object, label: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BattleProfileError(f"{label} 必须是整数")
    if not minimum <= value <= maximum:
        raise BattleProfileError(f"{label} 必须在 {minimum} 到 {maximum} 之间")
    return value


def _optional_bool(data: Mapping[str, Any], key: str, default: bool, label: str) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise BattleProfileError(f"{label}.{key} 必须是布尔值")
    return value


def _as_object(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise BattleProfileError(f"{label} 必须是对象")
    return value


def _as_list(value: object, label: str) -> list[Any]:
    if not isinstance(value, list):
        raise BattleProfileError(f"{label} 必须是数组")
    return value


@dataclass(frozen=True)
class Target:
    type: str
    selector: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], label: str) -> "Target":
        _reject_unknown(data, {"type", "selector"}, label)
        target_type = _require_string(data.get("type"), f"{label}.type")
        if target_type not in TARGET_TYPES:
            raise BattleProfileError(f"{label}.type 不受支持: {target_type}")
        selector_value = data.get("selector")
        selector: str | None = None
        if selector_value is not None:
            selector = _require_string(selector_value, f"{label}.selector")
            if selector not in TARGET_SELECTORS:
                raise BattleProfileError(f"{label}.selector 不受支持: {selector}")
            if not target_type.endswith("_follower"):
                raise BattleProfileError(f"{label} 只有随从目标可以设置 selector")
        return cls(target_type, selector)


@dataclass(frozen=True)
class CardEffects:
    """Known card mechanics; independent of a deck's play preferences."""

    summon_count: int = 0
    leader_damage: int = 0
    self_damage: int = 0
    damage_lowest_health: bool = False
    last_words_draw: int = 0
    last_words_self_damage: int = 0
    evolve_targets_enemy: bool = False
    summon_card_id: str | None = None
    summon_if_ahead: bool = False
    grants_storm_to: str | None = None
    storm_attack: int = 0
    attack_per_other_follower: int = 0

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], label: str) -> "CardEffects":
        _reject_unknown(data, {"summon_count", "leader_damage", "self_damage", "damage_lowest_health",
                              "last_words_draw", "last_words_self_damage", "evolve_targets_enemy",
                              "summon_card_id", "summon_if_ahead", "grants_storm_to", "storm_attack",
                              "attack_per_other_follower"}, label)
        return cls(
            summon_count=_require_int(data.get("summon_count", 0), f"{label}.summon_count", 0, 4),
            leader_damage=_require_int(data.get("leader_damage", 0), f"{label}.leader_damage", 0, 20),
            self_damage=_require_int(data.get("self_damage", 0), f"{label}.self_damage", 0, 20),
            damage_lowest_health=_optional_bool(data, "damage_lowest_health", False, label),
            last_words_draw=_require_int(data.get("last_words_draw", 0), f"{label}.last_words_draw", 0, 9),
            last_words_self_damage=_require_int(data.get("last_words_self_damage", 0),
                                                f"{label}.last_words_self_damage", 0, 20),
            evolve_targets_enemy=_optional_bool(data, "evolve_targets_enemy", False, label),
            summon_card_id=_require_id(data["summon_card_id"], f"{label}.summon_card_id")
            if "summon_card_id" in data else None,
            summon_if_ahead=_optional_bool(data, "summon_if_ahead", False, label),
            grants_storm_to=_require_id(data["grants_storm_to"], f"{label}.grants_storm_to")
            if "grants_storm_to" in data else None,
            storm_attack=_require_int(data.get("storm_attack", 0), f"{label}.storm_attack", 0, 99),
            attack_per_other_follower=_require_int(data.get("attack_per_other_follower", 0),
                                                   f"{label}.attack_per_other_follower", 0, 20),
        )


@dataclass(frozen=True)
class CardDefinition:
    id: str
    name: str
    type: str
    base_cost: int
    templates: tuple[str, ...]
    default_target: Target
    allowed_targets: frozenset[str]
    traits: frozenset[str]
    aliases: tuple[str, ...] = ()
    deck_code_id: str | None = None
    effects: CardEffects = field(default_factory=CardEffects)
    name_only: bool = False

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], label: str) -> "CardDefinition":
        _reject_unknown(
            data,
            {
                "id",
                "name",
                "type",
                "base_cost",
                "templates",
                "default_target",
                "allowed_targets",
                "traits",
                "aliases",
                "deck_code_id",
                "effects",
                "name_only",
            },
            label,
        )
        card_id = _require_id(data.get("id"), f"{label}.id")
        name = _require_string(data.get("name"), f"{label}.name")
        card_type = _require_string(data.get("type"), f"{label}.type")
        if card_type not in {"follower", "spell", "amulet"}:
            raise BattleProfileError(f"{label}.type 不受支持: {card_type}")
        base_cost = _require_int(data.get("base_cost"), f"{label}.base_cost", 0, 20)

        templates = tuple(
            _require_string(item, f"{label}.templates[]")
            for item in _as_list(data.get("templates"), f"{label}.templates")
        )
        if not templates or len(set(templates)) != len(templates):
            raise BattleProfileError(f"{label}.templates 必须是非空且不重复的数组")

        allowed_targets = frozenset(
            _require_string(item, f"{label}.allowed_targets[]")
            for item in _as_list(data.get("allowed_targets"), f"{label}.allowed_targets")
        )
        if not allowed_targets or not allowed_targets <= TARGET_TYPES:
            raise BattleProfileError(f"{label}.allowed_targets 包含不支持的目标")
        default_target_name = _require_string(
            data.get("default_target"), f"{label}.default_target"
        )
        if default_target_name not in allowed_targets:
            raise BattleProfileError(
                f"{label}.default_target 必须出现在 allowed_targets 中"
            )

        traits = frozenset(
            _require_string(item, f"{label}.traits[]")
            for item in _as_list(data.get("traits", []), f"{label}.traits")
        )
        supported_traits = {"storm", "conditional_storm", "rush", "ward", "generated"}
        if not traits <= supported_traits:
            raise BattleProfileError(f"{label}.traits 包含不支持的特性")
        aliases = tuple(
            _require_string(item, f"{label}.aliases[]")
            for item in _as_list(data.get("aliases", []), f"{label}.aliases")
        )
        if len(set(aliases)) != len(aliases) or name in aliases:
            raise BattleProfileError(f"{label}.aliases 必须不重复且不能包含主名称")
        deck_code_id = data.get("deck_code_id")
        if deck_code_id is not None and not isinstance(deck_code_id, str):
            raise BattleProfileError(f"{label}.deck_code_id 必须是字符串")
        return cls(
            id=card_id,
            name=name,
            type=card_type,
            base_cost=base_cost,
            templates=templates,
            default_target=Target(default_target_name),
            allowed_targets=allowed_targets,
            traits=traits,
            aliases=aliases,
            deck_code_id=deck_code_id,
            name_only=_optional_bool(data, "name_only", False, label),
            effects=CardEffects.from_dict(_as_object(data.get("effects", {}), f"{label}.effects"), f"{label}.effects"),
        )


@dataclass(frozen=True)
class UnknownFollower:
    """Evidence from a hand slot only. Never inserted in a catalog or a deck."""
    id: None = None
    type: str = "follower"
    name_only: bool = True
    effects: CardEffects = CardEffects()
    default_target: Target = Target("none")


@dataclass(frozen=True)
class CardCatalog:
    cards: Mapping[str, CardDefinition]
    schema_version: int = 1
    deck_code_aliases: Mapping[str, str] = field(default_factory=dict)

    def played_card(self, card_id: str | None) -> CardDefinition | UnknownFollower:
        # The only anonymous action allowed by the midrange policy is a verified follower.
        return self.cards[card_id] if card_id is not None else UnknownFollower()

    @property
    def by_deck_code(self) -> dict[str, str]:
        """Different printings can share a base card ID and an OCR title."""
        codes = {card.deck_code_id: cid for cid, card in self.cards.items() if card.deck_code_id}
        codes.update(self.deck_code_aliases)
        return codes

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CardCatalog":
        _reject_unknown(data, {"schema_version", "cards"}, "card_catalog")
        version = _require_int(data.get("schema_version"), "schema_version", 1, 1)
        cards: dict[str, CardDefinition] = {}
        for index, raw in enumerate(
            _as_list(data.get("cards"), "cards"), start=1
        ):
            card = CardDefinition.from_dict(
                _as_object(raw, f"cards[{index}]"), f"cards[{index}]"
            )
            if card.id in cards:
                raise BattleProfileError(f"card_catalog 包含重复卡牌 ID: {card.id}")
            cards[card.id] = card
        for card in cards.values():
            for follower in (card.effects.summon_card_id, card.effects.grants_storm_to):
                if follower is not None and (follower not in cards or cards[follower].type != "follower"):
                    raise BattleProfileError(f"{card.id} 引用了未知随从: {follower}")
        return cls(cards=cards, schema_version=version)


@dataclass(frozen=True)
class DeckEntry:
    card_id: str
    copies: int


@dataclass(frozen=True)
class PlayCondition:
    minimum_energy: int = 0
    minimum_board_slots: int = 0
    enemy_ward: str = "any"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], label: str) -> "PlayCondition":
        _reject_unknown(
            data,
            {"minimum_energy", "minimum_board_slots", "enemy_ward"},
            label,
        )
        minimum_energy = _require_int(
            data.get("minimum_energy", 0), f"{label}.minimum_energy", 0, 20
        )
        minimum_board_slots = _require_int(
            data.get("minimum_board_slots", 0),
            f"{label}.minimum_board_slots",
            0,
            5,
        )
        enemy_ward = _require_string(
            data.get("enemy_ward", "any"), f"{label}.enemy_ward"
        )
        if enemy_ward not in {"any", "present", "absent"}:
            raise BattleProfileError(f"{label}.enemy_ward 不受支持: {enemy_ward}")
        return cls(minimum_energy, minimum_board_slots, enemy_ward)


@dataclass(frozen=True)
class CardRule:
    enabled: bool = True
    play_priority: int = 0
    target: Target | None = None
    max_uses_per_turn: int = 3
    when: PlayCondition = field(default_factory=PlayCondition)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], label: str) -> "CardRule":
        _reject_unknown(
            data,
            {"enabled", "play_priority", "target", "max_uses_per_turn", "when"},
            label,
        )
        target_data = data.get("target")
        target = (
            Target.from_dict(_as_object(target_data, f"{label}.target"), f"{label}.target")
            if target_data is not None
            else None
        )
        when_data = _as_object(data.get("when", {}), f"{label}.when")
        return cls(
            enabled=_optional_bool(data, "enabled", True, label),
            play_priority=_require_int(
                data.get("play_priority", 0), f"{label}.play_priority", -1000, 1000
            ),
            target=target,
            max_uses_per_turn=_require_int(
                data.get("max_uses_per_turn", 3),
                f"{label}.max_uses_per_turn",
                1,
                20,
            ),
            when=PlayCondition.from_dict(when_data, f"{label}.when"),
        )


@dataclass(frozen=True)
class ComboStep:
    card_id: str
    target: Target | None = None


@dataclass(frozen=True)
class ComboRule:
    id: str
    priority: int
    steps: tuple[ComboStep, ...]

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], label: str) -> "ComboRule":
        _reject_unknown(data, {"id", "priority", "steps"}, label)
        steps: list[ComboStep] = []
        for index, raw in enumerate(_as_list(data.get("steps"), f"{label}.steps"), start=1):
            step_data = _as_object(raw, f"{label}.steps[{index}]")
            _reject_unknown(step_data, {"card_id", "target"}, f"{label}.steps[{index}]")
            target_data = step_data.get("target")
            steps.append(
                ComboStep(
                    card_id=_require_id(
                        step_data.get("card_id"), f"{label}.steps[{index}].card_id"
                    ),
                    target=(
                        Target.from_dict(
                            _as_object(target_data, f"{label}.steps[{index}].target"),
                            f"{label}.steps[{index}].target",
                        )
                        if target_data is not None
                        else None
                    ),
                )
            )
        if not steps:
            raise BattleProfileError(f"{label}.steps 不能为空")
        return cls(
            id=_require_id(data.get("id"), f"{label}.id"),
            priority=_require_int(
                data.get("priority"), f"{label}.priority", -1000, 1000
            ),
            steps=tuple(steps),
        )


@dataclass(frozen=True)
class AttackPolicy:
    clear_ward: bool = True
    otherwise: str = "enemy_leader"
    attacker_order: str = "lowest_attack_first"
    resume_play: bool = False

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AttackPolicy":
        label = "attack"
        _reject_unknown(data, {"clear_ward", "otherwise", "attacker_order", "resume_play"}, label)
        otherwise = _require_string(data.get("otherwise", "enemy_leader"), "attack.otherwise")
        if otherwise not in {"enemy_leader", "enemy_follower"}:
            raise BattleProfileError(f"attack.otherwise 不受支持: {otherwise}")
        attacker_order = _require_string(
            data.get("attacker_order", "lowest_attack_first"),
            "attack.attacker_order",
        )
        if attacker_order not in {
            "left_to_right",
            "lowest_attack_first",
            "highest_attack_first",
        }:
            raise BattleProfileError(
                f"attack.attacker_order 不受支持: {attacker_order}"
            )
        return cls(
            clear_ward=_optional_bool(data, "clear_ward", True, label),
            otherwise=otherwise,
            attacker_order=attacker_order,
            resume_play=_optional_bool(data, "resume_play", False, label),
        )


@dataclass(frozen=True)
class EvolutionPolicy:
    enabled: bool = True
    prefer_can_attack: bool = True
    card_priority: tuple[str, ...] = ()
    type_order: tuple[str, ...] = ("super", "normal")
    after_play: bool = False

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "EvolutionPolicy":
        label = "evolution"
        _reject_unknown(
            data, {"enabled", "prefer_can_attack", "card_priority", "type_order", "after_play"}, label
        )
        card_priority = tuple(
            _require_id(item, "evolution.card_priority[]")
            for item in _as_list(data.get("card_priority", []), "evolution.card_priority")
        )
        if len(set(card_priority)) != len(card_priority):
            raise BattleProfileError("evolution.card_priority 不能重复")
        type_order = tuple(
            _require_string(item, "evolution.type_order[]")
            for item in _as_list(
                data.get("type_order", ["super", "normal"]), "evolution.type_order"
            )
        )
        if not type_order or len(set(type_order)) != len(type_order):
            raise BattleProfileError("evolution.type_order 必须非空且不能重复")
        if not set(type_order) <= {"super", "normal"}:
            raise BattleProfileError("evolution.type_order 只能包含 super 和 normal")
        return cls(
            enabled=_optional_bool(data, "enabled", True, label),
            prefer_can_attack=_optional_bool(data, "prefer_can_attack", True, label),
            card_priority=card_priority,
            type_order=type_order,
            after_play=_optional_bool(data, "after_play", False, label),
        )


@dataclass(frozen=True)
class MulliganPolicy:
    enabled: bool = True
    keep: tuple[str, ...] = ()
    keep_all_if_any_kept: bool = False

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "MulliganPolicy":
        label = "mulligan"
        _reject_unknown(data, {"enabled", "keep", "keep_all_if_any_kept"}, label)
        keep = tuple(
            _require_id(item, "mulligan.keep[]")
            for item in _as_list(data.get("keep", []), "mulligan.keep")
        )
        if len(set(keep)) != len(keep):
            raise BattleProfileError("mulligan.keep 不能重复")
        return cls(
            enabled=_optional_bool(data, "enabled", True, label),
            keep=keep,
            keep_all_if_any_kept=_optional_bool(
                data, "keep_all_if_any_kept", False, label
            ),
        )


@dataclass(frozen=True)
class SafetyPolicy:
    max_actions_per_turn: int = 30
    max_retries_per_action: int = 1
    no_progress_limit: int = 3

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SafetyPolicy":
        _reject_unknown(
            data,
            {"max_actions_per_turn", "max_retries_per_action", "no_progress_limit"},
            "safety",
        )
        return cls(
            max_actions_per_turn=_require_int(
                data.get("max_actions_per_turn", 30),
                "safety.max_actions_per_turn",
                1,
                100,
            ),
            max_retries_per_action=_require_int(
                data.get("max_retries_per_action", 1),
                "safety.max_retries_per_action",
                0,
                5,
            ),
            no_progress_limit=_require_int(
                data.get("no_progress_limit", 3),
                "safety.no_progress_limit",
                1,
                10,
            ),
        )


@dataclass(frozen=True)
class BattleProfile:
    id: str
    name: str
    description: str
    deck: tuple[DeckEntry, ...]
    cards: Mapping[str, CardRule]
    combos: tuple[ComboRule, ...]
    attack: AttackPolicy
    evolution: EvolutionPolicy
    mulligan: MulliganPolicy
    safety: SafetyPolicy
    schema_version: int = 1
    play_mode: str = "priority"
    strategy: str = "generic"
    use_extra_energy: bool | None = None
    recommended_deck_code: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "BattleProfile":
        _reject_unknown(
            data,
            {
                "$schema",
                "schema_version",
                "id",
                "name",
                "description",
                "recommended_deck_code",
                "deck",
                "cards",
                "combos",
                "attack",
                "evolution",
                "mulligan",
                "safety",
                "play_mode",
                "strategy",
                "use_extra_energy",
            },
            "battle_profile",
        )
        version = _require_int(data.get("schema_version"), "schema_version", 1, 1)
        deck: list[DeckEntry] = []
        for index, raw in enumerate(_as_list(data.get("deck"), "deck"), start=1):
            item = _as_object(raw, f"deck[{index}]")
            _reject_unknown(item, {"card_id", "copies"}, f"deck[{index}]")
            deck.append(
                DeckEntry(
                    _require_id(item.get("card_id"), f"deck[{index}].card_id"),
                    _require_int(item.get("copies"), f"deck[{index}].copies", 1, 3),
                )
            )
        if len({item.card_id for item in deck}) != len(deck):
            raise BattleProfileError("deck 不能包含重复 card_id")
        if sum(item.copies for item in deck) > 40:
            raise BattleProfileError("deck 的卡牌总数不能超过 40")

        cards_data = _as_object(data.get("cards"), "cards")
        cards = {
            _require_id(card_id, "cards 的键"): CardRule.from_dict(
                _as_object(rule, f"cards.{card_id}"), f"cards.{card_id}"
            )
            for card_id, rule in cards_data.items()
        }

        combos = tuple(
            ComboRule.from_dict(_as_object(raw, f"combos[{index}]"), f"combos[{index}]")
            for index, raw in enumerate(
                _as_list(data.get("combos", []), "combos"), start=1
            )
        )
        if len({combo.id for combo in combos}) != len(combos):
            raise BattleProfileError("combos 不能包含重复 id")

        description = data.get("description", "")
        code = None
        if "recommended_deck_code" in data:
            code = _require_string(data["recommended_deck_code"], "recommended_deck_code")
            if len(code) > 512:
                raise BattleProfileError("recommended_deck_code 超过 512 个字符")
        if not isinstance(description, str):
            raise BattleProfileError("description 必须是字符串")
        play_mode = _require_string(data.get("play_mode", "priority"), "play_mode")
        if play_mode not in {"priority", "maximize_energy"}:
            raise BattleProfileError(f"play_mode 不受支持: {play_mode}")
        strategy = _require_string(data.get("strategy", "generic"), "strategy")
        if strategy not in {"generic", "aggro_nightmare", "midrange"}:
            raise BattleProfileError(f"strategy 不受支持: {strategy}")
        if strategy == "midrange":
            if deck or combos or play_mode != "priority":
                raise BattleProfileError("通用中速按当前手牌出牌，deck 和 combos 必须为空，使用 priority 模式")
        elif not deck:
            raise BattleProfileError("deck 不能为空")
        return cls(
            id=_require_id(data.get("id"), "id"),
            name=_require_string(data.get("name"), "name"),
            description=description,
            recommended_deck_code=code,
            deck=tuple(deck),
            cards=cards,
            combos=combos,
            attack=AttackPolicy.from_dict(
                _as_object(data.get("attack", {}), "attack")
            ),
            evolution=EvolutionPolicy.from_dict(
                _as_object(data.get("evolution", {}), "evolution")
            ),
            mulligan=MulliganPolicy.from_dict(
                _as_object(data.get("mulligan", {}), "mulligan")
            ),
            safety=SafetyPolicy.from_dict(
                _as_object(data.get("safety", {}), "safety")
            ),
            schema_version=version,
            play_mode=play_mode,
            strategy=strategy,
            use_extra_energy=_optional_bool(data, "use_extra_energy", False, "battle_profile")
            if "use_extra_energy" in data else None,
        )


@dataclass(frozen=True)
class ObservedCard:
    card_id: str | None
    hand_index: int
    playable: bool
    observed_cost: int | None = None
    observed_type: str | None = None

    def __post_init__(self) -> None:
        if self.card_id is not None and not VALID_ID.fullmatch(self.card_id):
            raise ValueError(f"非法观测卡牌 ID: {self.card_id!r}")
        if self.hand_index < 1:
            raise ValueError("hand_index 必须是正整数")
        if self.observed_cost is not None and self.observed_cost < 0:
            raise ValueError("observed_cost 不能是负数")


@dataclass(frozen=True)
class BattleState:
    energy: int
    board_slots: int
    enemy_has_ward: bool
    hand: tuple[ObservedCard, ...]
    # Counts are compared for equality but the mapping itself is not hashable.
    # A projection always copies it; per-decision searches can cache the state.
    played_counts: Mapping[str, int] = field(default_factory=dict, hash=False)
    ally_health: int | None = None
    enemy_health: int | None = None
    remaining_actions: int | None = None
    goals: BattleGoals = BattleGoals()
    # Indexed like the board. Omit spent, ineligible and unreadable attackers.
    ally_attacks: tuple[int | None, ...] = ()

    def __post_init__(self) -> None:
        if not 0 <= self.energy <= 20:
            raise ValueError("energy 必须在 0 到 20 之间")
        if not 0 <= self.board_slots <= 5:
            raise ValueError("board_slots 必须在 0 到 5 之间")
        if len(self.ally_attacks) > 5 or any(
            value is not None and not 0 <= value <= 99 for value in self.ally_attacks
        ):
            raise ValueError("场攻数据超出范围")
        indexes = [card.hand_index for card in self.hand]
        if len(set(indexes)) != len(indexes):
            raise ValueError("hand 不能包含重复 hand_index")
        if any(count < 0 for count in self.played_counts.values()):
            raise ValueError("played_counts 不能包含负数")
        for value in (self.ally_health, self.enemy_health):
            if value is not None and not 1 <= value <= 99:
                raise ValueError("已知主战者生命值必须在 1 到 99 之间")
        if self.remaining_actions is not None and not 0 <= self.remaining_actions <= 100:
            raise ValueError("remaining_actions 必须在 0 到 100 之间")


@dataclass(frozen=True)
class PlannedCardPlay:
    card_id: str | None
    target: Target
    hand_index: int


@dataclass(frozen=True)
class ActionPlan:
    reason: str
    priority: int
    steps: tuple[PlannedCardPlay, ...]
    attack_index: int | None = None
    use_extra_energy: bool = False
