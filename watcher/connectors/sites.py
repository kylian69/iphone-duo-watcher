"""Revendeurs et opérateurs. Ajouter un site = une classe ici (ou dans un nouveau module
du paquet) + son bloc dans config.yaml + les URL produit des modèles."""

from __future__ import annotations

import re

from ..config import ModelConfig
from ..dates import parse_delay
from ..models import Channel, ItemState, Status
from .base import FormatError, register
from .retail import RetailConnector, visible_text


@register("orange")
class OrangeConnector(RetailConnector):
    """Fiche rendue en JavaScript (`fetcher: playwright`). Le prix du JSON-LD est celui
    avec forfait ; le prix sans forfait n'est pas publié sur la fiche."""

    label = "Orange"
    is_operator = True

    def parse(self, page: str, m: ModelConfig, url: str) -> ItemState:
        item = super().parse(page, m, url)
        no_plan = self._regex_price(visible_text(page), "price_without_plan_patterns", self.price_without_plan_patterns)
        if item.price_with_plan is None and item.extra.get("source") == "json-ld" and not no_plan:
            item.price_with_plan, item.price = item.price, None
        return item


@register("bouygues")
class BouyguesConnector(RetailConnector):
    """Une URL par variante (`…/apple-iphone-duo-ciel-nocturne-512-go`). Le HTML embarque
    les données Next.js de toutes les variantes (prix sans forfait `prices.initial`) mais le
    stock (`stockDetails`) n'y figure que pour la variante de l'URL ; sur la page générique,
    c'est la variante par défaut. Le JSON-LD n'est pas fiable : son `price` est l'apport
    initial d'un financement."""

    label = "Bouygues Telecom"
    is_operator = True

    def parse(self, page: str, m: ModelConfig, url: str) -> ItemState:
        self.detect_block(page)
        data = page.replace('\\"', '"')
        if '"stockDetails"' not in data:
            return super().parse(page, m, url)
        cap = re.search(r"(\d+\s?(?:Go|To))\s+(.+)$", m.name)
        if not cap:
            raise FormatError(f"Capacité/coloris illisibles dans le nom du modèle ({m.id})")
        capacity, color = cap.group(1), cap.group(2)
        variant = re.search(rf'"color":"{re.escape(color)}","capacity":"{re.escape(capacity)}"', data, re.I)
        if not variant:
            raise FormatError(f"Variante {color} {capacity} absente de la page ({m.id})")
        before = data[max(0, variant.start() - 6000):variant.start()]
        prices = re.findall(r'"prices":\{"initial":([\d.]+)', before)
        price = float(prices[-1]) if prices else None
        tail = re.match(r'[^{}]*?"quantity":\d+,"stockDetails":\{(.*?)"stock":\{', data[variant.end():], re.S)
        if not tail:
            raise FormatError(f"Stock de la variante {color} {capacity} chargé en JavaScript ({m.id})")
        details = tail.group(1)

        def flag(name: str) -> bool:
            return f'"{name}":true' in details

        if flag("isPreorder") or flag("isAvailableSoon"):
            status = Status.PREORDER
        elif flag("isInStock"):
            status = Status.AVAILABLE
        else:
            status = Status.UNAVAILABLE
        ship = re.search(r'"closestShippingDate":"([^"]*)"', details)
        date_text = f"livré {ship.group(1)}" if ship and ship.group(1) else None
        delay = parse_delay(date_text) if status is not Status.UNAVAILABLE else None
        return ItemState(
            connector=self.name, model_id=m.id, channel=Channel.DELIVERY, status=status,
            delay_days=delay, date_text=date_text if status is not Status.UNAVAILABLE else None,
            price=price, price_with_plan=None, url=url, extra={"source": "next-data"},
        )


@register("sfr")
class SfrConnector(RetailConnector):
    label = "SFR"
    is_operator = True
    # « Livraison gratuite en 24h » est affiché sur toutes les fiches, même en précommande
    preorder_delivery_patterns = [r"exp[ée]di[ée]e?s?\s+(?:à|a) partir du\s+\d{1,2}/\d{1,2}(?:/\d{2,4})?"]
    # JSON-LD « PreOrder » vu sur une fiche affichant « En rupture de stock » (256 Go Blanc).
    # Badge de la fiche seulement : le sélecteur de couleur cite aussi l'autre coloris.
    unavailable_markers = [r'class="red-dot dot[^"]*">\s*En rupture de stock']


@register("boulanger")
class BoulangerConnector(RetailConnector):
    label = "Boulanger"
    # JSON-LD « InStock » même en précommande ; le badge (retiré par moments) ou le bouton
    # « sortie nationale » du bloc livraison (page rendue) font foi
    preorder_markers = [r'class="flap__content"[^>]*>\s*Pr[ée]commande', r"js-national-release"]
    # Bloc livraison de la fiche (page rendue) ; les bandeaux « retrait express sous 30min »
    # et « Retrait 30 min en magasin » du site ne correspondent pas
    delivery_patterns = [r"(?:retrait en magasin|livraison [àa] domicile)(?:\s+offerte?)?\s+[^.<\n]{0,30}?"
                         r"(?:\d{1,2}(?:er)?\s+[a-zéû]+|\d{1,2}/\d{1,2}|demain|aujourd['’]hui)"]


@register("fnac")
class FnacConnector(RetailConnector):
    label = "Fnac"


@register("darty")
class DartyConnector(RetailConnector):
    label = "Darty"


@register("cdiscount")
class CdiscountConnector(RetailConnector):
    label = "Cdiscount"


@register("amazon")
class AmazonConnector(RetailConnector):
    label = "Amazon.fr"
    unavailable_patterns = RetailConnector.unavailable_patterns + [r"actuellement indisponible"]
