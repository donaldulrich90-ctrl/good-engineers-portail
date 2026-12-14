"""Appels sortants du portail vers les deux applications.

Deux usages :
  1. Rapport consolidé : lire les métriques d'une entreprise sur une période.
  2. Propagation d'état : quand on (dé)coche un module, dire à l'application
     d'activer / désactiver l'entreprise (sécurité en plus du SSO).

Tous les appels portent l'en-tête X-Service-Key (clé de service partagée) et
sont « best effort » : une application injoignable ne doit jamais casser
l'enregistrement d'une entreprise ni le rapport.
"""
import logging

import requests
from django.conf import settings

log = logging.getLogger("portail.services")

_HEADERS = {"X-Service-Key": settings.SERVICE_API_KEY}


# --------------------------------------------------------------------------
# 1. Métriques (rapport consolidé)
# --------------------------------------------------------------------------
def fetch_forage_metrics(enterprise_id, start, end):
    url = f"{settings.FORAGE_BASE_URL}/api/service/metrics"
    params = {"enterpriseId": enterprise_id, "start": start, "end": end}
    try:
        r = requests.get(url, params=params, headers=_HEADERS,
                         timeout=settings.METRICS_HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json(), None
    except Exception as e:  # noqa: BLE001
        log.warning("Forage metrics KO: %s", e)
        return None, str(e)


def fetch_mine_metrics(tenant_id, start, end):
    url = f"{settings.MINE_BASE_URL}/api/service/metrics/"
    params = {"tenant": tenant_id, "start": start, "end": end}
    try:
        r = requests.get(url, params=params, headers=_HEADERS,
                         timeout=settings.METRICS_HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json(), None
    except Exception as e:  # noqa: BLE001
        log.warning("Mine metrics KO: %s", e)
        return None, str(e)


def fetch_forage_plan(enterprise_id):
    url = f"{settings.FORAGE_BASE_URL}/api/service/plan"
    try:
        r = requests.get(url, params={"enterpriseId": enterprise_id}, headers=_HEADERS,
                         timeout=settings.METRICS_HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json(), None
    except Exception as e:  # noqa: BLE001
        log.warning("Forage plan KO: %s", e)
        return None, str(e)


def fetch_mine_plan(tenant_id):
    url = f"{settings.MINE_BASE_URL}/api/service/plan/"
    try:
        r = requests.get(url, params={"tenant": tenant_id}, headers=_HEADERS,
                         timeout=settings.METRICS_HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json(), None
    except Exception as e:  # noqa: BLE001
        log.warning("Mine plan KO: %s", e)
        return None, str(e)


def fetch_forage_besoins(enterprise_id):
    url = f"{settings.FORAGE_BASE_URL}/api/service/besoins"
    try:
        r = requests.get(url, params={"enterpriseId": enterprise_id}, headers=_HEADERS,
                         timeout=settings.METRICS_HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json(), None
    except Exception as e:  # noqa: BLE001
        log.warning("Forage besoins KO: %s", e)
        return None, str(e)


def fetch_mine_besoins(tenant_id):
    url = f"{settings.MINE_BASE_URL}/api/service/besoins/"
    try:
        r = requests.get(url, params={"tenant": tenant_id}, headers=_HEADERS,
                         timeout=settings.METRICS_HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json(), None
    except Exception as e:  # noqa: BLE001
        log.warning("Mine besoins KO: %s", e)
        return None, str(e)


def fetch_forage_soustraitants(enterprise_id, period):
    url = f"{settings.FORAGE_BASE_URL}/api/service/soustraitants"
    try:
        r = requests.get(url, params={"enterpriseId": enterprise_id, "period": period},
                         headers=_HEADERS, timeout=settings.METRICS_HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json(), None
    except Exception as e:  # noqa: BLE001
        log.warning("Forage sous-traitants KO: %s", e)
        return None, str(e)


def fetch_mine_soustraitants(tenant_id, period):
    url = f"{settings.MINE_BASE_URL}/api/service/soustraitants/"
    try:
        r = requests.get(url, params={"tenant": tenant_id, "period": period},
                         headers=_HEADERS, timeout=settings.METRICS_HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json(), None
    except Exception as e:  # noqa: BLE001
        log.warning("Mine sous-traitants KO: %s", e)
        return None, str(e)


# --------------------------------------------------------------------------
# 2. Propagation d'état d'un module (activation / détachement)
# --------------------------------------------------------------------------
def propager_etat_forage(enterprise_id, active: bool):
    if enterprise_id is None:
        return
    url = f"{settings.FORAGE_BASE_URL}/api/service/module-state"
    _post_state(url, {"enterpriseId": enterprise_id, "active": bool(active)}, "Forage")


def propager_etat_mine(tenant_id, active: bool):
    if not tenant_id:
        return
    url = f"{settings.MINE_BASE_URL}/api/service/module-state/"
    _post_state(url, {"tenant": tenant_id, "active": bool(active)}, "Mine")


def creer_entreprise_forage(nom, slug, type_mine=""):
    """Crée (ou retrouve/synchronise) l'entreprise dans Forage. Renvoie (enterpriseId, erreur).

    type_mine ('ciel_ouvert'|'souterrain'|'carriere') est propagé comme domaine
    d'activité unique côté Forage (cloisonnement de l'environnement).
    """
    url = f"{settings.FORAGE_BASE_URL}/api/service/enterprise"
    payload = {"name": nom, "slug": slug}
    if type_mine:
        payload["type_mine"] = type_mine
    try:
        r = requests.post(url, json=payload, headers=_HEADERS,
                          timeout=settings.METRICS_HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json().get("id"), None
    except Exception as e:  # noqa: BLE001
        log.warning("Création entreprise Forage KO (%s): %s", nom, e)
        return None, str(e)


def creer_entreprise_mine(nom, slug, type_mine=""):
    """Crée (ou retrouve/synchronise) le tenant dans la Mine. Renvoie (tenant, erreur).

    type_mine est propagé pour cloisonner les onglets côté Mine.
    """
    url = f"{settings.MINE_BASE_URL}/api/service/enterprise/"
    payload = {"name": nom, "tenant": slug}
    if type_mine:
        payload["type_mine"] = type_mine
    try:
        r = requests.post(url, json=payload, headers=_HEADERS,
                          timeout=settings.METRICS_HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json().get("tenant"), None
    except Exception as e:  # noqa: BLE001
        log.warning("Création entreprise Mine KO (%s): %s", nom, e)
        return None, str(e)


# --------------------------------------------------------------------------
# Prestart (fiches pré-démarrage) : entreprise, forfait, état, utilisation
# --------------------------------------------------------------------------
PRESTART_LOGO_MAX = 400_000  # caractères (data URI) acceptés par le Prestart : le logo part sur les téléphones


def logo_pour_prestart(logo):
    """Logo réduit pour le Prestart (512 px au plus) : il est envoyé à chaque téléphone.
    Sans Pillow, ou si l'image est illisible, on n'envoie le logo que s'il est déjà assez léger."""
    if not logo:
        return ""
    try:
        import base64
        import io

        from PIL import Image

        _entete, donnees = logo.split(",", 1)
        img = Image.open(io.BytesIO(base64.b64decode(donnees)))
        img.load()
        img = img.convert("RGBA") if img.mode not in ("RGB", "RGBA") else img
        img.thumbnail((512, 512))
        sortie = io.BytesIO()
        img.save(sortie, format="PNG", optimize=True)
        reduit = "data:image/png;base64," + base64.b64encode(sortie.getvalue()).decode("ascii")
        if len(reduit) > PRESTART_LOGO_MAX:  # image très détaillée : JPEG sur fond blanc
            fond = Image.new("RGB", img.size, (255, 255, 255))
            fond.paste(img, mask=img.split()[-1] if img.mode == "RGBA" else None)
            sortie = io.BytesIO()
            fond.save(sortie, format="JPEG", quality=85, optimize=True)
            reduit = "data:image/jpeg;base64," + base64.b64encode(sortie.getvalue()).decode("ascii")
        if len(reduit) <= PRESTART_LOGO_MAX:
            return reduit
    except Exception as e:  # noqa: BLE001
        log.info("Logo Prestart non réduit : %s", e)
    return logo if len(logo) <= PRESTART_LOGO_MAX else ""


def creer_entreprise_prestart(*, tenant, nom, logo, active, fin, max_engins, max_telephones, max_sites,
                              forage_id=None, mine_id=None):
    """Crée ou met à jour l'entreprise dans le Prestart avec son forfait. Renvoie (tenant, erreur).
    Le Prestart bloque au-delà des quantités ; après `fin` : 7 jours de grâce puis blocage.
    forage_id / mine_id : la même entreprise dans GEDRILLING et GEMining ; leur volet Santé & sécurité
    y retrouve ses fiches Prestart (vide = lien retiré)."""
    url = f"{settings.PRESTART_BASE_URL}/api/service/enterprise"
    payload = {
        "tenant": tenant, "name": nom, "logo": logo_pour_prestart(logo), "active": bool(active),
        "fin": fin.isoformat() if fin else "",
        "max_engins": int(max_engins or 0), "max_telephones": int(max_telephones or 0),
        "max_sites": int(max_sites or 0),
        "forage_id": str(forage_id) if forage_id else "",
        "mine_id": str(mine_id) if mine_id else "",
    }
    try:
        r = requests.post(url, json=payload, headers=_HEADERS, timeout=settings.METRICS_HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json().get("tenant"), None
    except Exception as e:  # noqa: BLE001
        log.warning("Création entreprise Prestart KO (%s): %s", nom, e)
        return None, str(e)


def propager_etat_prestart(tenant_id, active: bool):
    """Suspendre (active=False) ouvre 7 jours de grâce côté Prestart, puis bloque."""
    if not tenant_id:
        return
    url = f"{settings.PRESTART_BASE_URL}/api/service/module-state"
    _post_state(url, {"tenant": tenant_id, "active": bool(active)}, "Prestart")


def fetch_prestart_usage(tenant_id):
    """Engins, téléphones, sites utilisés, fiches du mois, limites et état de l'abonnement."""
    url = f"{settings.PRESTART_BASE_URL}/api/service/usage"
    try:
        r = requests.get(url, params={"tenant": tenant_id}, headers=_HEADERS, timeout=5)
        r.raise_for_status()
        return r.json(), None
    except Exception as e:  # noqa: BLE001
        log.warning("Prestart usage KO: %s", e)
        return None, str(e)


def fetch_prestart_affiches(tenant_id):
    """Sites ouverts de l'entreprise et lien (valable 12 h) vers leurs affiches QR à imprimer.
    Le QR de chaque affiche ouvre le Prestart avec le code du site : employés et personnes
    extérieures (sous-traitants, visiteurs) y activent leur téléphone, en français, anglais, hindi ou chinois."""
    url = f"{settings.PRESTART_BASE_URL}/api/service/affiches"
    try:
        r = requests.get(url, params={"tenant": tenant_id}, headers=_HEADERS, timeout=5)
        r.raise_for_status()
        return r.json(), None
    except Exception as e:  # noqa: BLE001
        log.warning("Prestart affiches KO: %s", e)
        return None, str(e)


def creer_user_forage(enterprise_id, username, password, role):
    """Crée/maj le compte dans l'app Forage. Renvoie (ok, erreur)."""
    if enterprise_id is None:
        return False, "entreprise Forage non reliée"
    url = f"{settings.FORAGE_BASE_URL}/api/service/user"
    body = {"enterpriseId": enterprise_id, "username": username,
            "password": password, "role": role, "name": username}
    return _post_user(url, body, "Forage")


def creer_user_mine(tenant_id, username, password, role):
    """Crée/maj le compte dans l'app Mine. Renvoie (ok, erreur)."""
    if not tenant_id:
        return False, "tenant Mine non relié"
    url = f"{settings.MINE_BASE_URL}/api/service/user/"
    body = {"tenant": tenant_id, "username": username,
            "password": password, "role": role}
    return _post_user(url, body, "Mine")


def _post_user(url, body, label):
    try:
        r = requests.post(url, json=body, headers=_HEADERS,
                          timeout=settings.METRICS_HTTP_TIMEOUT)
        r.raise_for_status()
        return True, None
    except Exception as e:  # noqa: BLE001
        log.warning("Création compte %s KO (%s): %s", label, body.get("username"), e)
        return False, str(e)


def _post_state(url, body, label):
    try:
        r = requests.post(url, json=body, headers=_HEADERS,
                          timeout=settings.METRICS_HTTP_TIMEOUT)
        r.raise_for_status()
    except Exception as e:  # noqa: BLE001
        # Non bloquant : le SSO refuse déjà l'accès à un module décoché.
        log.warning("Propagation état %s KO (%s): %s", label, body, e)


# --------------------------------------------------------------------------
# Vue du poste (direction) : avancement d'un poste côté mine et côté forage
# --------------------------------------------------------------------------
def fetch_forage_poste(enterprise_id, jour, poste):
    url = f"{settings.FORAGE_BASE_URL}/api/service/poste"
    params = {"enterpriseId": enterprise_id, "date": jour, "shift": poste}
    try:
        r = requests.get(url, params=params, headers=_HEADERS, timeout=settings.METRICS_HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json(), None
    except Exception as e:  # noqa: BLE001
        log.warning("Forage poste KO: %s", e)
        return None, str(e)


def fetch_mine_poste(tenant_id, jour, poste):
    url = f"{settings.MINE_BASE_URL}/api/service/poste/"
    params = {"tenant": tenant_id, "date": jour, "poste": poste}
    try:
        r = requests.get(url, params=params, headers=_HEADERS, timeout=settings.METRICS_HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json(), None
    except Exception as e:  # noqa: BLE001
        log.warning("Mine poste KO: %s", e)
        return None, str(e)
