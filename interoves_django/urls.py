"""interoves_django URL Configuration

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/2.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.contrib import admin
from django.contrib.auth.views import LogoutView
from django.shortcuts import redirect
from django.urls import include, path, re_path
from django.utils.http import urlencode
from django.views.generic import RedirectView, TemplateView

from games.ops.social.views import social_queue_instagram_jpg
from games.ops.telegram.transport.urls import urlpatterns as telegram_urlpatterns
from games.ops.workers.handlers.background import background_worker
from games.ops.workers.handlers.identity import identity_worker
from games.ops.workers.handlers.integrations import integrations_worker
from games.ops.workers.handlers.word_salad import recheck_worker, word_salad_worker
from games.site.views.account.ticket import nowpayments_ipn, tribute_webhook, yookassa_webhook
from games.site.views.pages import ui as ui_views
from games.site.views.pages.meta import deploy_version
from games.site.views.pages.public.analytics import analytics_goal_ack
from games.site.views.pages.public.feed import instagram_feed, ladder_teaser_jpg
from games.site.views.pages.public.health import live as health_live, ready as health_ready
from games.site.views.pages.public.legal import legal_page
from games.site.views.pages.public.order import order_game_landing
from games.site.views.pages.public.robots import robots_txt, root_icon
from games.site.views.pages.public.vote import next_game_autumn_vote_page, next_game_vote_page
from microsites import views as microsites_views

nutrimatic_patterns = [
    path("", microsites_views.nutrimatic_search, name="nutrimatic_home"),
    re_path(
        r"^(?P<rel_path>[-a-zA-Z0-9_.]+)$",
        microsites_views.nutrimatic_web_file,
    ),
]

eurovision_booklet_patterns = [
    path(
        "",
        microsites_views.eurovision_booklet_index,
        name="eurovision_booklet_index",
    ),
    path(
        "editions/eurovision-asia-2026/assets/<path:relpath>",
        microsites_views.eurovision_booklet_asia_assets,
        name="eurovision_booklet_asia_assets",
    ),
    path(
        "2026asia/pdf/<str:filename>",
        microsites_views.eurovision_booklet_asia_pdf,
        name="eurovision_booklet_asia_pdf",
    ),
    path(
        "2026asia/eurovision-asia-2026/html/<slug:slug>/<path:relpath>",
        microsites_views.eurovision_booklet_asia_html_bundle,
        name="eurovision_booklet_asia_html_asset",
    ),
    path(
        "2026asia/eurovision-asia-2026/html/<slug:slug>/",
        microsites_views.eurovision_booklet_asia_html_bundle,
        kwargs={"relpath": "index.html"},
        name="eurovision_booklet_asia_html",
    ),
    path(
        "2026asia/",
        microsites_views.eurovision_booklet_asia_2026,
        name="eurovision_booklet_asia_2026",
    ),
    path(
        "assets/<path:relpath>",
        microsites_views.eurovision_booklet_shared_assets,
        name="eurovision_booklet_assets",
    ),
    path(
        "2026/pdf/<str:filename>",
        microsites_views.eurovision_booklet_pdf,
        name="eurovision_booklet_pdf",
    ),
    path(
        "2026/html/<slug:slug>/<path:relpath>",
        microsites_views.eurovision_booklet_html_bundle,
        name="eurovision_booklet_html_asset",
    ),
    path(
        "2026/html/<slug:slug>/",
        microsites_views.eurovision_booklet_html_bundle,
        kwargs={"relpath": "index.html"},
        name="eurovision_booklet_html",
    ),
    path(
        "2026/",
        microsites_views.eurovision_booklet_2026,
        name="eurovision_booklet_2026",
    ),
]


urlpatterns = [
    path('robots.txt', robots_txt, name='robots_txt'),
    path('favicon.ico', root_icon, {'path': 'img/favicon/favicon.ico'}),
    path('apple-touch-icon.png', root_icon, {'path': 'img/favicon/apple-icon-180x180.png'}),
    path('apple-touch-icon-precomposed.png', root_icon, {'path': 'img/favicon/apple-icon-180x180.png'}),
    path('admin/', admin.site.urls),
    path('accounts/login/', lambda request: redirect('/?' + urlencode({'login': 1, **({'next': request.GET['next']} if request.GET.get('next') else {})}))),
    # Bare /accounts/ would 404 inside allauth; its AccountMiddleware then
    # redirects via request.auser() (Django 5+ only) and 500s under ASGI on 4.2.
    path('accounts/', RedirectView.as_view(url='/accounts/login/', query_string=True)),
    path('accounts/', include('allauth.urls')),
    path('logout/', LogoutView.as_view(), name='logout'),

    path('sellers/', legal_page, {'document': 'sellers'}, name='sellers'),
    path('terms/', legal_page, {'document': 'terms'}, name='terms'),
    path('terms/russia/', legal_page, {'document': 'terms_russia'}, name='terms_russia'),
    path('terms/armenia/', legal_page, {'document': 'terms_armenia'}, name='terms_armenia'),
    path('terms/crypto/', legal_page, {'document': 'terms_crypto'}, name='terms_crypto'),
    path('terms/tribute/', legal_page, {'document': 'terms_tribute'}, name='terms_tribute'),
    path('refunds/', legal_page, {'document': 'refunds'}, name='refunds'),
    path('privacy/', legal_page, {'document': 'privacy'}, name='privacy'),
    path('contacts/', legal_page, {'document': 'contacts'}, name='contacts'),
    re_path(r'^privacy-policy/?$', RedirectView.as_view(url='/privacy/', permanent=True, query_string=True)),
    re_path(r'^terms-of-use/?$', RedirectView.as_view(url='/terms/', permanent=True, query_string=True)),
    path('tickets/', RedirectView.as_view(url='/pay/tickets/', permanent=True), name='legacy_tickets'),
    re_path(r'^ticket-agreement/?$', RedirectView.as_view(url='/terms/russia/', permanent=True, query_string=True)),
    path('about/', TemplateView.as_view(template_name='site/about.html'), name='about'),
    path('vpn/', TemplateView.as_view(template_name="site/pigeon_vpn.html"), name='pigeon_vpn'),
    path('donate/', ui_views.donate_page, name='donate'),
    path('vote/next-game/2026/october-november/', next_game_autumn_vote_page, name='next_game_vote_autumn'),
    path('vote/next-game/2026/september/', next_game_vote_page, name='next_game_vote'),
    path(
        'vote/next-game/',
        RedirectView.as_view(pattern_name='next_game_vote', permanent=True, query_string=True),
    ),
    path('donate/create-crypto-payment/', ui_views.create_crypto_donation, name='donate_create_crypto'),
    path('donate/status/<str:public_token>/', ui_views.donation_status, name='donate_status'),
    path('instagram/', instagram_feed, name='instagram_feed'),
    path('ladder/<int:number>/teaser.jpg', ladder_teaser_jpg, name='ladder_teaser_jpg'),
    path(
        'social/queue/<int:pk>/instagram.jpg',
        social_queue_instagram_jpg,
        name='social_queue_instagram_jpg',
    ),
    path('order-game/', order_game_landing, name='order_game_landing'),
    path('corporate/', RedirectView.as_view(url='/order-game/', permanent=True), name='corporate_landing'),

    path('yookassa/webhook/', yookassa_webhook, name='yookassa_webhook'),
    path('nowpayments/ipn/', nowpayments_ipn, name='nowpayments_ipn'),
    path('tribute/webhook/', tribute_webhook, name='tribute_webhook'),
    path('telegram/', include(telegram_urlpatterns)),
    # ALB uses the dependency-free liveness endpoint. Keep /health/ as the
    # detailed operational check for DB, Redis caches and storage.
    path('health/live/', health_live, name='health_live'),
    path('health/ready/', health_ready, name='health_ready'),
    path('health/', include('health_check.urls')),
    path('internal/worker/word-salad-recheck/', word_salad_worker, name='word_salad_worker'),
    path('internal/worker/recheck/', recheck_worker, name='recheck_worker'),
    path('internal/worker/background/', background_worker, name='background_worker'),
    path('internal/worker/integrations/', integrations_worker, name='integrations_worker'),
    path('internal/worker/identity/', identity_worker, name='identity_worker'),
    path('meta/deploy-version/', deploy_version, name='deploy_version'),
    path('analytics/goals/ack/', analytics_goal_ack, name='analytics_goal_ack'),

    path('explorer/', include('explorer.urls')),

    path('support/', include('games.console.http.urls')),

    path("nutrimatic-ru/", include(nutrimatic_patterns)),
    path("eurovision_booklet/", include(eurovision_booklet_patterns)),

    # Main UI still POSTs to /send_attempt/, links to /games/..., /register/, team moderation URLs.
    path('', include('games.site.urls.root')),
    path('old/', include('games.site.urls.old')),
    path('', include('games.site.urls.ui')),
    path('', include('games.site.urls.new')),
]

# In development, serve from STATICFILES_DIRS and app static (not only STATIC_ROOT).
# Plain static(STATIC_URL, STATIC_ROOT) misses files that exist only under static/ until collectstatic.
if settings.DEBUG and not getattr(settings, "IS_PROD", False):
    from django.conf.urls.static import static
    from django.contrib.staticfiles.urls import staticfiles_urlpatterns

    urlpatterns += staticfiles_urlpatterns()
    if getattr(settings, 'MEDIA_ROOT', None):
        urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

handler404 = 'games.site.http.errors.page_not_found'
