from core.models import AuditLog


def record_audit(
    *,
    organization_id,
    actor_id,
    action,
    entity_type,
    entity_id,
    event_id=None,
    details=None,
):
    return AuditLog.objects.create(
        organization_id=organization_id,
        event_id=event_id,
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        details=details or {},
    )
