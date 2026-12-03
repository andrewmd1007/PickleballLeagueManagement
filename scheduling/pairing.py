from collections import Counter
from random import Random


def group_rounds(pairs, participants):
    rounds = []
    for pair in pairs:
        people = set(participants(pair))
        for round_pairs, busy in rounds:
            if busy.isdisjoint(people):
                round_pairs.append(pair)
                busy.update(people)
                break
        else:
            rounds.append(([pair], people))
    return [round_pairs for round_pairs, _ in rounds]


def round_robin(entrants, target=None):
    entrants = list(entrants)
    count = len(entrants)
    if count < 2:
        raise ValueError("At least two complete teams are required.")
    if target is not None and (not 1 <= target < count or count * target % 2):
        raise ValueError("Equal match counts require a target below the team count and an even number of total appearances.")

    if target is None or count % 2 == 0:
        if count % 2:
            entrants.append(None)
        rounds = []
        for _ in range(target if target is not None else len(entrants) - 1):
            half = len(entrants) // 2
            rounds.append([
                (left, right)
                for left, right in zip(entrants[:half], reversed(entrants[half:]))
                if left is not None and right is not None
            ])
            entrants[1:] = entrants[-1:] + entrants[1:-1]
        return rounds

    # Each offset contributes two distinct opponents per entrant in an odd field.
    pairs = (
        (entrants[index], entrants[(index + offset) % count])
        for offset in range(1, target // 2 + 1)
        for index in range(count)
    )
    return group_rounds(pairs, lambda pair: pair)


def scramble(players, target, seed):
    players = list(players)
    if len(players) < 4 or not target or len(players) * target % 4:
        raise ValueError("Scramble requires four or more players and a total appearance count divisible by four.")

    random = Random(seed)
    best = None
    for _ in range(16):
        remaining = dict.fromkeys(players, target)
        partnerships = Counter()
        opponents = Counter()
        matches = []
        for _ in range(len(players) * target // 4):
            random.shuffle(players)
            group = sorted(players, key=remaining.get, reverse=True)[:4]
            a, b, c, d = group
            choices = [((a, b), (c, d)), ((a, c), (b, d)), ((a, d), (b, c))]

            def pair_cost(sides):
                left, right = sides
                return (
                    sum(partnerships[frozenset(side)] for side in sides),
                    sum(opponents[frozenset((x, y))] for x in left for y in right),
                )

            left, right = min(choices, key=pair_cost)
            partnerships.update((frozenset(left), frozenset(right)))
            opponents.update(frozenset((x, y)) for x in left for y in right)
            for player in group:
                remaining[player] -= 1
            matches.append((left, right))

        score = (
            sum(value * (value - 1) // 2 for value in partnerships.values()),
            sum(value * (value - 1) // 2 for value in opponents.values()),
        )
        if best is None or score < best[0]:
            best = score, matches
    appearances = (Counter(), Counter())
    for left, right in best[1]:
        appearances[0].update((frozenset(left), frozenset(right)))
        appearances[1].update(frozenset((x, y)) for x in left for y in right)
    repeats = tuple(sum(value - 1 for value in counts.values()) for counts in appearances)
    return best[1], repeats
