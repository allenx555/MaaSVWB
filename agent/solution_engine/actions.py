from __future__ import annotations


SUPPORTED_ACTIONS = frozenset(
    {
        "tap",
        "swipe",
        "wait",
        "key",
        "verify",
        "confirm_mulligan",
        "mulligan",
        "read_energy",
        "use_extra_energy",
        "play_card",
        "fuse_card",
        "select_hand_cards",
        "attack",
        "select_target",
        "select_choice",
        "select_hand_card",
        "evolve",
        "activate_amulet",
        "confirm_activation",
        "show_spellboost",
        "open_battle_record",
        "show_battle_info",
        "inspect_invocation",
        "end_turn",
        "skip_dialogue",
        "inspect_card",
        "inspect_crest",
        "wait_free_play",
        "replay_mumu_script",
    }
)
