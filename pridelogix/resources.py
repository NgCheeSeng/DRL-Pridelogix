def intersects(start, end, other_start, other_end):
    """Half-open occupancy works in either seconds or minutes."""
    return start < other_end and other_start < end


def free_workers(worker_ids, unavailable, start, release, claims):
    occupied = {worker for workers, left, right in claims if intersects(start, release, left, right)
                for worker in workers}
    return tuple(worker for worker in worker_ids if worker not in occupied
                 and not any(intersects(start, release, left, right)
                             for left, right in unavailable.get(worker, ())))


def free_docks(compatible_ids, unavailable, start, release, claims):
    occupied = {dock for dock, left, right in claims if intersects(start, release, left, right)}
    return tuple(dock for dock in compatible_ids if dock not in occupied
                 and not any(intersects(start, release, left, right)
                             for left, right in unavailable.get(dock, ())))
