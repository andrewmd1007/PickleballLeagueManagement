def first_round_seeds(count):
    if count < 2:
        raise ValueError("At least two teams are required.")
    order = [1, 2]
    while len(order) < count:
        complement = len(order) * 2 + 1
        order = [slot for seed in order for slot in (seed, complement - seed)]
    slots = [seed if seed <= count else None for seed in order]
    return list(zip(slots[::2], slots[1::2]))
