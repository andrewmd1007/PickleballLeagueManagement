from collections import Counter

from django.core.exceptions import ValidationError


def validate_games(games, target, margin, series, cap=None, override=False):
    if series not in (1, 3, 5) or not 1 <= len(games) <= series:
        raise ValidationError("Enter the games required for this match series.")
    wins_needed = series // 2 + 1
    wins = Counter()

    for number, (one, two) in enumerate(games, start=1):
        if any(type(value) is not int or not 0 <= value <= 32767 for value in (one, two)):
            raise ValidationError(f"Game {number} requires whole scores from 0 to 32,767.")
        if one == two:
            raise ValidationError(f"Game {number} must have a winner.")
        winner, loser = max(one, two), min(one, two)
        natural_finish = max(target, loser + margin)
        required_finish = min(natural_finish, cap) if cap is not None else natural_finish
        if not override and (winner != required_finish or (cap is not None and loser >= cap)):
            raise ValidationError(f"Game {number} must end at the first legal winning score.")
        side = 1 if one > two else 2
        wins[side] += 1
        if wins[side] == wins_needed:
            if number != len(games):
                raise ValidationError("Remove games entered after the match was decided.")
            return side

    raise ValidationError("Enter enough games to decide the match.")
