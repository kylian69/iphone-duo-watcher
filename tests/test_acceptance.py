"""Critères d'acceptation du cahier des charges, sur données simulées."""

from watcher.models import Event, Priority, Status
from watcher.notify import Notifier

from .conftest import FIX, make_settings, run


def _sent_priorities(svc):
    return [ev.priority for ch, ev in svc.notifier.sent if ch == "telegram"]


async def _once(svc, name):
    conn = next(c for c in svc.connectors if c.name == name)
    await svc.run_once(conn)
    await svc.notifier.wait_calls()


def test_apple_pickup_urgent_once(env):
    svc, apis, store = env({"apple": {"fixture": str(FIX / "apple_pickup_available.json")}})
    run(_once(svc, "apple"))
    assert _sent_priorities(svc) == [Priority.HIGH]
    assert len(apis.by("telegram")) == 1 and len(apis.by("discord")) == 1 and len(apis.by("callmebot")) == 1
    call = apis.by("callmebot")[0].url.params["text"]
    assert "256 Go Ciel nocturne" in call and "Part-Dieu" in call
    assert "<@999>" in apis.bodies("discord")[0]["content"]
    # même état → aucune nouvelle alerte
    run(_once(svc, "apple"))
    assert len(apis.by("telegram")) == 1 and len(apis.by("callmebot")) == 1


def test_apple_unavailable_is_silent_then_change_is_urgent(env):
    svc, apis, store = env({"apple": {"fixture": str(FIX / "apple_unavailable.json")}})
    run(_once(svc, "apple"))
    assert apis.requests == []
    svc.connectors[0].opts["fixture"] = str(FIX / "apple_pickup_available.json")
    run(_once(svc, "apple"))
    assert _sent_priorities(svc) == [Priority.HIGH]
    # retour en rupture → message simple, pas d'appel
    svc.connectors[0].opts["fixture"] = str(FIX / "apple_unavailable.json")
    run(_once(svc, "apple"))
    assert _sent_priorities(svc) == [Priority.HIGH, Priority.MEDIUM]
    assert len(apis.by("callmebot")) == 1


def _only(site, ids, url="https://exemple.invalid"):
    """Ne garde l'URL `site` que pour les modèles `ids`."""

    def patch(app):
        for m in app.models:
            if m.id in ids:
                m.urls[site] = url
            else:
                m.urls.pop(site, None)

    return patch


def test_retailer_priority_vs_secondary(env):
    page = str(FIX / "boulanger_available.html")
    svc, apis, _ = env({"boulanger": {"fixtures": {"duo-256-ciel": page, "duo-2to-blanc": page}}},
                       models_patch=_only("boulanger", ("duo-256-ciel", "duo-2to-blanc")))
    # même fiche simulée pour les deux : on vérifie la règle de priorité par modèle
    run(_once(svc, "boulanger"))
    prios = sorted(_sent_priorities(svc))
    assert prios == [Priority.MEDIUM, Priority.HIGH]
    assert len(apis.by("callmebot")) == 1  # un seul appel, pour le prioritaire
    titles = [ev.title for ch, ev in svc.notifier.sent if ch == "telegram"]
    assert any("256 Go Ciel nocturne" in t and "Boulanger" in t for t in titles)


def test_one_broken_url_does_not_hide_other_models(env):
    svc, apis, store = env({"boulanger": {"fixtures": {"duo-256-ciel": str(FIX / "boulanger_available.html")}}},
                           models_patch=_only("boulanger", ("duo-256-ciel", "duo-256-blanc")))
    run(_once(svc, "boulanger"))  # duo-256-blanc → HTTP 404 simulé
    assert [i.model_id for i in store.items("boulanger")] == ["duo-256-ciel"]
    assert store.get_health("boulanger").state == "OK"


def test_operator_prices(env):
    svc, apis, store = env({"orange": {"fixtures": {"duo-256-ciel": str(FIX / "orange_available.html")}}},
                           models_patch=_only("orange", ("duo-256-ciel",)))
    run(_once(svc, "orange"))
    item = store.items("orange")[0]
    assert item.price == 2339.0 and item.price_with_plan == 1469.0 and item.delay_days == 2
    body = apis.bodies("telegram")[0]["text"]
    assert "sans forfait" in body and "avec forfait" in body


def test_email_alert_processed_once(env):
    svc, apis, store = env({"email": {"fixture": str(FIX / "email_fnac_alert.eml"),
                                       "rules": [{"site": "Fnac", "from": ["fnac.com"],
                                                  "keywords": ["disponible", "de retour"],
                                                  "require_product": "iphone\\s*duo", "link_domains": ["fnac.com"]}]}})
    run(_once(svc, "email"))
    run(_once(svc, "email"))
    assert _sent_priorities(svc) == [Priority.HIGH]
    assert len(apis.by("callmebot")) == 1
    ev = svc.notifier.sent[0][1]
    assert "256 Go Ciel nocturne" in ev.body and ev.url.startswith("https://www.fnac.com/a21000000")


def test_email_unknown_model_is_urgent_and_newsletter_ignored(env):
    rules = [{"site": "Amazon (Keepa)", "from": ["keepa.com"], "keywords": ["in stock"],
              "require_product": "iphone\\s*duo", "link_domains": ["amazon.fr"]},
             {"site": "Fnac", "from": ["fnac.com"], "keywords": ["disponible"], "require_product": "iphone\\s*duo"}]
    svc, apis, _ = env({"email": {"fixture": str(FIX / "email_newsletter.eml"), "rules": rules}})
    run(_once(svc, "email"))
    assert apis.requests == []
    svc.connectors[0].opts["fixture"] = str(FIX / "email_keepa_unknown.eml")
    run(_once(svc, "email"))
    assert _sent_priorities(svc) == [Priority.HIGH]
    ev = svc.notifier.sent[0][1]
    assert "non identifié" in ev.body and ev.url == "https://www.amazon.fr/dp/B0EXAMPLE1"


def test_email_disabled_without_imap(env):
    svc, _, store = env({"email": {"rules": []}})
    assert svc.connectors == [] and "IMAP" in svc.disabled["email"]
    assert store.get_health("email").state == "DÉSACTIVÉ"


def test_broken_channel_does_not_block_others(env):
    svc, apis, _ = env({"apple": {"fixture": str(FIX / "apple_pickup_available.json")}}, fail=("telegram",))
    run(_once(svc, "apple"))
    assert len(apis.by("discord")) == 1 and len(apis.by("callmebot")) == 1


def test_callmebot_failure_does_not_block_messages(env):
    svc, apis, _ = env({"apple": {"fixture": str(FIX / "apple_pickup_available.json")}}, fail=("callmebot",))
    run(_once(svc, "apple"))
    run(svc.notifier.wait_calls())
    sent = [ev for ch, ev in svc.notifier.sent if ch == "telegram"]
    assert sent[0].priority is Priority.HIGH and len(apis.by("discord")) >= 1  # l'alerte part quand même
    assert [ev.title for ev in sent if ev.kind == "tech"] == ["Appel d'alerte impossible"]


def test_misconfigured_channel_skipped(env):
    svc, apis, _ = env({"apple": {"fixture": str(FIX / "apple_pickup_available.json")}},
                       settings=make_settings(discord_webhook_url=""))
    run(_once(svc, "apple"))
    assert apis.by("discord") == [] and len(apis.by("telegram")) == 1


def test_blocked_connector_single_alert_and_isolation(env):
    svc, apis, store = env({
        "fnac": {"fixtures": {"duo-256-ciel": str(FIX / "fnac_blocked.html")}},
        "apple": {"fixture": str(FIX / "apple_pickup_available.json")},
    }, models_patch=_only("fnac", ("duo-256-ciel",)))

    async def scenario():
        fnac = next(c for c in svc.connectors if c.name == "fnac")
        apple = next(c for c in svc.connectors if c.name == "apple")
        delays = [await svc.run_once(fnac) for _ in range(6)]
        await svc.run_once(apple)
        await svc.notifier.wait_calls()
        return delays

    delays = run(scenario())
    tech = [ev for ch, ev in svc.notifier.sent if ch == "telegram" and ev.kind == "tech"]
    assert len(tech) == 1 and "bloqué" in tech[0].title
    assert store.get_health("fnac").state == "DÉGRADÉ"
    assert delays[-1] > delays[0] * 4  # attente progressive
    assert any(ev.priority is Priority.HIGH for ch, ev in svc.notifier.sent)  # Apple non impacté

    # rétablissement : une seule alerte
    svc.connectors[0].opts["fixtures"] = {"duo-256-ciel": str(FIX / "boulanger_unavailable.html")}
    run(_once(svc, "fnac"))
    run(_once(svc, "fnac"))
    rec = [ev for ch, ev in svc.notifier.sent if ch == "telegram" and ev.kind == "recovery"]
    assert len(rec) == 1
    assert store.get_health("fnac").state == "OK"


def test_call_grouping_and_rate_limit(env):
    svc, apis, store = env({})
    n: Notifier = svc.notifier

    async def scenario():
        n.queue_call("iPhone Duo 256 Go disponible en retrait à Part-Dieu")
        n.queue_call("iPhone Duo 256 Go disponible chez Boulanger")
        await n.wait_calls()

    run(scenario())
    calls = apis.by("callmebot")
    assert len(calls) == 1
    assert "Part-Dieu" in calls[0].url.params["text"] and "Boulanger" in calls[0].url.params["text"]
    assert n._cooldown_left(300) > 250  # prochain appel différé (limite 5 min)


def test_apple_call_gap_70s_only_for_apple(env):
    import time

    svc, apis, store = env({})
    n: Notifier = svc.notifier
    store.set_meta("last_call_ts", str(time.time() - 71))  # appel précédent il y a 71 s

    async def scenario():
        n.queue_call("iPhone Duo mis à jour chez Apple", 70)
        await n.wait_calls()

    run(scenario())
    assert len(apis.by("callmebot")) == 1  # Apple : 70 s suffisent
    store.set_meta("last_call_ts", str(time.time() - 71))
    assert n._cooldown_left(n.s.callmebot_min_interval_min * 60) > 200  # autres sites : toujours 5 min

    from watcher.service import Service

    class _C:
        opts = {"call_min_interval_s": 30}  # sous la limite CallMeBot → relevé à 70 s

    class _Other:
        opts = {}

    ev = Service._with_call_gap(_C(), Event(Priority.HIGH, "t", "b", call_text="x"))
    assert ev.call_min_interval_s == 70
    assert Service._with_call_gap(_Other(), Event(Priority.HIGH, "t", "b", call_text="x")).call_min_interval_s is None


def test_test_command_hits_every_channel(env):
    svc, apis, _ = env({})
    results = run(svc.notifier.test_all())
    assert results["telegram"] == "envoyé" and results["discord"] == "envoyé" and results["callmebot"] == "appel lancé"
    d = apis.bodies("discord")[0]
    assert d["content"].startswith("<@999>") and d["allowed_mentions"] == {"users": ["999"]}
    assert apis.bodies("telegram")[0]["disable_notification"] is False


def test_startup_dashboard(env):
    svc, apis, _ = env({"apple": {"fixture": str(FIX / "apple_unavailable.json")}, "email": {"rules": []}})

    async def startup():
        for c in svc.connectors:
            await svc.run_once(c)
        return svc.dashboard()

    board = run(startup())
    assert "Apple Store — OK" in board and "Emails d'alerte — DÉSACTIVÉ" in board
    assert "256 Go Ciel nocturne" in board and "Part-Dieu : indisponible" in board


# --- Pages réelles capturées le 23/10/2026 (validation sur le homelab) -----------------

def _real(env, site, pages: dict):
    fixtures = {mid: str(FIX / f) for mid, f in pages.items()}
    svc, apis, store = env({site: {"fixtures": fixtures}}, models_patch=_only(site, tuple(pages)))
    run(_once(svc, site))
    return apis, {i.model_id: i for i in store.items(site)}, store


def test_real_boulanger_preorder_badge_beats_jsonld(env):
    # JSON-LD « InStock », badge « Précommande », aucune date ; « Livré avec : … séparément »
    # ne doit plus donner « 0 j » (faux appel urgent avant correction)
    apis, items, _ = _real(env, "boulanger", {"duo-256-ciel": "boulanger_preorder_real_20261023.html"})
    item = items["duo-256-ciel"]
    assert item.status is Status.PREORDER and item.delay_days is None and item.price == 2339.0
    assert apis.by("callmebot") == []


def test_real_sfr_preorder_uses_shipping_date(env):
    apis, items, _ = _real(env, "sfr", {"duo-256-ciel": "sfr_preorder_real_20261023.html",
                                        "duo-256-blanc": "sfr_outofstock_real_20261023.html",
                                        "duo-2to-ciel": "sfr_instock_real_20261023.html"})
    # JSON-LD « PreOrder » mais fiche « En rupture de stock » : la fiche fait foi
    assert items["duo-256-blanc"].status is Status.UNAVAILABLE
    pre = items["duo-256-ciel"]
    assert pre.status is Status.PREORDER and pre.price == 2339.0
    assert "07/12/2026" in (pre.date_text or "")  # et non « Livraison gratuite en 24h »
    stock = items["duo-2to-ciel"]
    assert stock.status is Status.AVAILABLE and stock.delay_days == 1 and stock.price == 3839.0
    assert apis.by("callmebot") == []  # 2 To : jamais d'appel ; précommande lointaine : pas d'appel


def test_real_bouygues_variant_data(env):
    _, items, store = _real(env, "bouygues", {"duo-256-blanc": "bouygues_real_20261023.html",
                                              "duo-256-ciel": "bouygues_real_20261023.html"})
    item = items["duo-256-blanc"]  # variante par défaut : seule à publier son stock sans JS
    assert item.status is Status.AVAILABLE and item.date_text == "livré à partir du 09/11"
    assert item.price == 2339.0 and item.price_with_plan is None  # et non 599,90 € (apport financement)
    assert "duo-256-ciel" not in items  # stock chargé en JavaScript → ignoré, sans masquer l'autre
    assert store.get_health("bouygues").state == "OK"


def test_real_amazon_out_of_stock(env):
    apis, items, _ = _real(env, "amazon", {"duo-256-ciel": "amazon_unavailable_real_20261023.html"})
    assert items["duo-256-ciel"].status is Status.UNAVAILABLE
    assert apis.requests == []


def test_real_orange_rendered_page(env):
    # Rendu Playwright : bandeaux « Retrait sous 2h » / « Livraison sous 3 à 5 jours »
    # ignorés (faux appel avant correction) ; 1 619 € = prix avec forfait
    opts = {"delivery_patterns": [r'livr[ée]e?s? (?:à|a) partir du\s+(?:\d{1,2}/\d{1,2}(?:/\d{2,4})?|\d{1,2}(?:er)?\s+[a-zéû]+\.?(?:\s+\d{4})?)',
                                  r'livr[ée]e?s? (?:d[èe]s|le) (?:demain|aujourd|\d)[^.<\n"]{0,30}'],
            "fixtures": {"duo-256-ciel": str(FIX / "orange_rendered_real_20261023.html")}}
    svc, apis, store = env({"orange": opts}, models_patch=_only("orange", ("duo-256-ciel",)))
    run(_once(svc, "orange"))
    item = store.items("orange")[0]
    assert item.status is Status.AVAILABLE and item.date_text == "Livré à partir du 16 novembre"
    assert item.price is None and item.price_with_plan == 1619.0


def test_real_boulanger_rendered_delivery_promise(env):
    # Page rendue (navigateur) : « Retrait en magasin à partir de jeudi 28 janvier » et bouton
    # « sortie nationale » → précommande lointaine, jamais « jeudi prochain »
    apis, items, _ = _real(env, "boulanger", {"duo-256-blanc": "boulanger_rendered_real_20261023.html"})
    item = items["duo-256-blanc"]
    assert item.status is Status.PREORDER and "janvier" in item.date_text and item.delay_days > 60
    assert apis.by("callmebot") == []


def test_real_boulanger_no_badge_no_date_never_calls(env):
    # Badge retiré, JSON-LD « InStock », aucune date (HTML statique) : faux appel du 23/10 17:18
    page = str(FIX / "boulanger_nobadge_real_20261023.html")
    svc, apis, store = env({"boulanger": {"fixtures": {"duo-256-blanc": page}, "urgent_if_delay_unknown": False}},
                           models_patch=_only("boulanger", ("duo-256-blanc",)))
    run(_once(svc, "boulanger"))
    item = store.items("boulanger")[0]
    assert item.status is Status.AVAILABLE and item.delay_days is None
    assert apis.by("callmebot") == [] and Priority.HIGH not in _sent_priorities(svc)


# --- Apple : robustesse ------------------------------------------------------

def _tech(svc):
    return [ev for ch, ev in svc.notifier.sent if ch == "telegram" and ev.kind == "tech"]


def test_apple_fallback_endpoint(env):
    legacy = (FIX / "apple_legacy_pickup_available.json").read_text(encoding="utf-8")
    svc, apis, _ = env({"apple": {}}, routes={
        "/fr/shop/fulfillment-messages": (200, '{"head": {"status": "200"}, "body": {"autre": {}}}'),
        "/fr/shop/retail/pickup-message": (200, legacy),
    })
    run(_once(svc, "apple"))
    run(_once(svc, "apple"))
    assert Priority.HIGH in _sent_priorities(svc)  # retrait Part-Dieu détecté via le secours
    assert len(_tech(svc)) == 1 and "secours" in _tech(svc)[0].title
    assert len(apis.by("callmebot")) == 1


def test_apple_missing_reference_alert_once(env):
    def bad_ref(app):
        app.model("duo-512-blanc").apple_part = "MZZZZF/A"

    svc, apis, _ = env({"apple": {"fixture": str(FIX / "apple_unavailable.json")}}, models_patch=bad_ref)
    run(_once(svc, "apple"))
    run(_once(svc, "apple"))
    tech = _tech(svc)
    assert len(tech) == 1 and "MZZZZF/A" in tech[0].title


def test_apple_blocked_alerts_after_two_failures(env):
    svc, apis, store = env({"apple": {"failure_threshold": 2}},
                           routes={"/fr/shop/fulfillment-messages": (429, "Too Many Requests")})
    conn = svc.connectors[0]
    run(svc.run_once(conn))
    assert _tech(svc) == []
    run(svc.run_once(conn))
    assert len(_tech(svc)) == 1 and "bloqué" in _tech(svc)[0].title
    assert not any(r.url.path.endswith("pickup-message") for _, r in apis.requests)  # pas de contournement


# --- Apple : message « Revenez vérifier » avant l'ouverture (pickup-message réel, 24/10) ---

PICKUP_URL = "https://www.apple.com/fr/shop/retail/pickup-message"


def test_real_apple_wait_message_change_is_urgent(env):
    wait = (FIX / "apple_pickup_wait_real_20261024.json").read_text(encoding="utf-8")
    svc, apis, store = env({"apple": {"base_url": PICKUP_URL, "batch_size": 8}},
                           routes={"/fr/shop/retail/pickup-message": (200, wait)})
    run(_once(svc, "apple"))
    run(_once(svc, "apple"))
    # Avant l'ouverture : aucun message, aucun appel, aucune requête sur l'endpoint bloqué
    assert Priority.HIGH not in _sent_priorities(svc) and apis.by("callmebot") == []
    assert not any(r.url.path.endswith("fulfillment-messages") for _, r in apis.requests)

    # Apple met à jour le message d'un seul modèle dans un seul magasin
    changed = wait.replace("Revenez vérifier la disponibilité le 24/10", "Indisponible aujourd’hui", 1)
    apis.routes["/fr/shop/retail/pickup-message"] = (200, changed)
    run(_once(svc, "apple"))
    run(_once(svc, "apple"))  # alerte une seule fois
    high = [ev for ch, ev in svc.notifier.sent if ch == "telegram" and ev.priority is Priority.HIGH]
    assert len(high) == 1 and "mise à jour" in high[0].title and "Indisponible aujourd’hui" in high[0].body
    assert len(apis.by("callmebot")) == 1


def test_callmebot_spam_refusal_warns_by_message(env):
    # Réponse HTTP 200 de CallMeBot du 24/10/2026 (texte reçu par l'utilisateur) : l'appel n'est pas parti
    spam = (FIX / "callmebot_spam_20261024.html").read_text(encoding="utf-8")
    svc, apis, _ = env({}, routes={"/start.php": (200, spam)})
    n: Notifier = svc.notifier

    async def scenario():
        n.queue_call("iPhone Duo disponible chez Boulanger")  # écart 5 min : pas de nouvel essai
        await n.wait_calls()

    run(scenario())
    assert len(apis.by("callmebot")) == 1 and not [t for ch, t in n.sent if ch == "callmebot"]
    tech = [ev for ch, ev in n.sent if ch == "telegram" and ev.kind == "tech"]
    assert len(tech) == 1 and "impossible" in tech[0].title and "@CallMeBot_API16" in tech[0].body


# --- ntfy : alarme répétée jusqu'à « Vu » -------------------------------------

def _ntfy_env(env, ack: bool):
    import json

    s = make_settings(ntfy_topic="sujet_test_123", ntfy_repeat_s=0.05, ntfy_max_minutes=0.01)
    svc, apis, _ = env({}, settings=s)
    published: list[dict] = []

    def publish(request):
        published.append(json.loads(request.content))
        return 200, "{}"

    def poll(request):
        if not ack or len(published) < 2:
            return 200, ""
        alarm_id = published[0]["actions"][0]["body"]
        return 200, json.dumps({"event": "message", "message": alarm_id}) + "\n"

    apis.routes["/"] = publish
    apis.routes["/sujet_test_123-vu/json"] = poll
    return svc, apis, published


def test_ntfy_alarm_repeats_until_deadline(env):
    svc, apis, published = _ntfy_env(env, ack=False)
    n: Notifier = svc.notifier
    ev = Event(Priority.HIGH, "iPhone Duo 256 Go disponible en retrait à Part-Dieu", "b",
               url="https://www.apple.com/fr/shop/buy-iphone/iphone-duo", call_text="x")

    async def scenario():
        await n.dispatch(ev)
        await n.wait_alarm()

    run(scenario())
    assert len(published) >= 3  # renvoyée jusqu'à la limite de temps
    first = published[0]
    assert first["topic"] == "sujet_test_123" and first["priority"] == 5
    assert first["click"].startswith("https://www.apple.com/") and "Part-Dieu" in first["title"]
    action = first["actions"][0]
    assert action["label"] == "Vu" and action["url"] == "https://ntfy.sh/sujet_test_123-vu"


def test_ntfy_alarm_stops_on_ack(env):
    svc, apis, published = _ntfy_env(env, ack=True)
    n: Notifier = svc.notifier

    async def scenario():
        await n.dispatch(Event(Priority.HIGH, "Apple : mise à jour", "b", call_text="x"))
        await n.wait_alarm()

    run(scenario())
    assert len(published) == 2  # « Vu » lu après le 2e envoi → arrêt


def test_ntfy_ignored_without_topic_and_for_medium(env):
    svc, apis, _ = env({})
    n: Notifier = svc.notifier
    res = run(n.dispatch(Event(Priority.HIGH, "t", "b", call_text="x")))
    assert res["ntfy"].startswith("ignoré") and n._alarm_task is None


def test_first_delay_counts_from_each_connector(env):
    # Au démarrage, Apple ne doit pas attendre la fin du site le plus lent (Playwright)
    import asyncio

    svc, apis, _ = env({"apple": {"fixture": str(FIX / "apple_unavailable.json")}})
    apple = svc.connectors[0]

    class Slow:
        name = "lent"

    started: dict[str, float] = {}

    async def fake_run_once(conn):
        if conn is not apple:
            await asyncio.sleep(0.5)
        return 1.0

    async def fake_loop(conn, first_delay):
        started[conn.name] = first_delay

    async def no_heartbeat():
        return None

    svc.connectors.append(Slow())
    svc.run_once, svc.loop, svc.heartbeat_loop = fake_run_once, fake_loop, no_heartbeat
    svc.dashboard = lambda: ""
    run(svc.run())
    assert started["apple"] < 0.6 and started["lent"] > 0.9
