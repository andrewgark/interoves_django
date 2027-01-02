"""«Отозвать» на страницах «Мои …»: отправленное предложение снова черновик."""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.views.decorators.http import require_POST

from games.abyss.kinds import get_kind
from games.abyss.views import offer_row
from games.club.offers.withdraw import OfferWithdrawError, withdraw_offer


@login_required
@require_POST
def offer_withdraw(request, kind, offer_id):
    if get_kind(kind) is None:
        raise Http404()
    try:
        offer = withdraw_offer(kind, request.user, offer_id)
    except OfferWithdrawError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'offer': offer_row(kind, offer)})
