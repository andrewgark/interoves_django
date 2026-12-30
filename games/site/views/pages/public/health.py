from django.db import DatabaseError, connection
from django.http import HttpResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from games.ops.health import ru_proxy


@require_GET
@never_cache
def live(request):
    """ALB liveness: prove Django/Daphne responds, without external dependencies.

    The one exception is UltraVDS's own check, which leaves a mark in
    the shared cache for the ru.interoves.com probe (games/ops/health/ru_proxy.py).
    """
    if request.META.get('HTTP_USER_AGENT') == ru_proxy.VPS_USER_AGENT:
        ru_proxy.record_vps_beat(timezone.now(), request.headers.get(ru_proxy.VISITOR_AGE_HEADER))
    return HttpResponse('ok', content_type='text/plain')


@require_GET
@never_cache
def ready(_request):
    """Readiness: prove the app can reach the production database."""
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            cursor.fetchone()
    except DatabaseError:
        return HttpResponse('unready', status=503, content_type='text/plain')
    return HttpResponse('ok', content_type='text/plain')
