"""Vues du portail.

Parcours type :
  1. L'utilisateur se connecte UNE fois sur le portail (login_view).
  2. Le tableau de bord (dashboard) affiche ses modules et le rapport.
  3. Il clique sur un module -> go_module mint un jeton SSO et redirige vers
     l'application, qui ouvre sa session toute seule. Pas de reconnexion.
"""
import json
import urllib.parse
from datetime import date, datetime

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.models import User
from django.db import transaction
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.text import slugify
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .models import (Employe, Entreprise, Facture, FactureLigne, JetonConsomme,
                     ModuleTarif, Paiement, PartagePoste, Pointage, Profil)
from .services import (
    creer_entreprise_forage,
    creer_entreprise_mine,
    creer_entreprise_prestart,
    fetch_prestart_affiches,
    fetch_prestart_usage,
    creer_user_forage,
    creer_user_mine,
    fetch_forage_besoins,
    fetch_forage_metrics,
    fetch_forage_plan,
    fetch_forage_poste,
    fetch_forage_soustraitants,
    fetch_mine_besoins,
    fetch_mine_metrics,
    fetch_mine_plan,
    fetch_mine_poste,
    fetch_mine_soustraitants,
)
from .sso import mint_token

OFFRE_LABELS = {"forage": "Forage seul", "mine": "Mine seule", "suite": "Suite intégrale", "prestart": "Prestart"}


def _offre(entreprise):
    tous = entreprise.modules_actifs()
    mods = [m for m in tous if m in ("forage", "mine")]
    if len(mods) >= 2:
        return "suite"
    if mods == ["forage"]:
        return "forage"
    if mods == ["mine"]:
        return "mine"
    if "prestart" in tous:
        return "prestart"
    return "aucune"


def _offre_label(entreprise):
    offre = _offre(entreprise)
    label = OFFRE_LABELS.get(offre, "—")
    if offre != "prestart" and "prestart" in entreprise.modules_actifs():
        label += " + Prestart"
    return label

MODULE_URLS = {"forage": settings.FORAGE_BASE_URL, "mine": settings.MINE_BASE_URL,
               "prestart": settings.PRESTART_BASE_URL}
MODULE_LABELS = {"forage": "Forage", "mine": "Mine", "prestart": "Prestart"}


def healthz(request):
    return HttpResponse("ok", content_type="text/plain")


# --------------------------------------------------------------------------
# Authentification
# --------------------------------------------------------------------------
@require_http_methods(["GET", "POST"])
def login_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    erreur = ""
    if request.method == "POST":
        username = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""
        user = authenticate(request, username=username, password=password)
        if user is None and username:
            # Connexion insensible à la casse : les téléphones mettent souvent
            # une majuscule automatique au premier caractère de l'identifiant.
            # On retrouve le compte quelle que soit la casse saisie, puis on
            # authentifie avec l'identifiant exact enregistré (le mot de passe
            # reste vérifié normalement).
            cand = User.objects.filter(username__iexact=username).first()
            if cand is not None:
                user = authenticate(request, username=cand.username, password=password)
        if user is not None:
            login(request, user)
            nxt = request.GET.get("next") or "dashboard"
            return redirect(nxt)
        erreur = "Identifiant ou mot de passe incorrect."
    return render(request, "portal/login.html", {"erreur": erreur})


def logout_view(request):
    logout(request)
    return redirect("login")


# --------------------------------------------------------------------------
# Tableau de bord
# --------------------------------------------------------------------------
def _profil(request):
    return getattr(request.user, "profil", None)


@login_required
def dashboard(request):
    profil = _profil(request)
    if profil is None:
        return render(request, "portal/sans_entreprise.html", status=200)

    ent = profil.entreprise
    modules = []
    for m in ("forage", "mine", "prestart"):
        modules.append({
            "cle": m,
            "label": MODULE_LABELS[m],
            "actif": m in ent.modules_actifs(),
            "accessible": profil.peut_acceder(m),
        })
    offre = _offre(ent)
    return render(request, "portal/dashboard.html", {
        "entreprise": ent,
        "modules": modules,
        "profil": profil,
        "offre": offre,
        "offre_label": _offre_label(ent),
        "est_suite": offre == "suite",
        "nb_modules": len(ent.modules_actifs()),
        "a_prestart": "prestart" in ent.modules_actifs(),
        "a_rapport": any(m in ("forage", "mine") for m in ent.modules_actifs()),
    })


# --------------------------------------------------------------------------
# Bascule : mint d'un jeton et redirection vers le module
# --------------------------------------------------------------------------
@login_required
def go_module(request, module):
    profil = _profil(request)
    if profil is None or module not in MODULE_URLS:
        return HttpResponseBadRequest("Module inconnu.")
    if not profil.peut_acceder(module):
        return render(request, "portal/acces_refuse.html",
                      {"module": MODULE_LABELS.get(module, module)}, status=403)

    username, role, ent_id = profil.identite_module(module)
    modules_actifs = [m for m in profil.entreprise.modules_actifs()
                      if profil.peut_acceder(m)]
    if module in ("forage", "mine"):
        modules_actifs = [m for m in modules_actifs if m in ("forage", "mine")]
    token, jti = mint_token(
        module=module, username=username, role=role, ent_id=ent_id,
        modules=modules_actifs, display_name=profil.user.get_full_name() or username,
    )
    JetonConsomme.objects.create(jti=jti, module=module, username=str(username))

    base = MODULE_URLS[module]
    # L'application expose /sso (Forage, Prestart) ou /sso/ (Mine) ; on envoie le jeton.
    sep = "/sso/" if module == "mine" else "/sso"
    url = f"{base}{sep}?token={urllib.parse.quote(token)}"
    return redirect(url)


# --------------------------------------------------------------------------
# API lue par la barre de bascule (facultatif : la barre peut être rendue
# côté application à partir du claim `mods` du jeton SSO).
# --------------------------------------------------------------------------
@login_required
def api_nav(request):
    profil = _profil(request)
    if profil is None:
        return JsonResponse({"modules": []})
    mods = [{"cle": m, "label": MODULE_LABELS[m],
             "url": f"{settings.PORTAIL_BASE_URL}/go/{m}/"}
            for m in profil.entreprise.modules_actifs()
            if m in ("forage", "mine") and profil.peut_acceder(m)]
    return JsonResponse({"portail": settings.PORTAIL_BASE_URL, "modules": mods})


# --------------------------------------------------------------------------
# Rapport consolidé
# --------------------------------------------------------------------------
def _periode(request):
    today = date.today()
    first = today.replace(day=1)
    try:
        start = datetime.strptime(request.GET.get("start", ""), "%Y-%m-%d").date()
    except ValueError:
        start = first
    try:
        end = datetime.strptime(request.GET.get("end", ""), "%Y-%m-%d").date()
    except ValueError:
        end = today
    if end < start:
        start, end = end, start
    return start, end


def _collecte(profil, start, end):
    """Interroge les modules actifs et renvoie un dict de sections."""
    ent = profil.entreprise
    s, e = start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")
    data = {"forage": None, "mine": None, "erreurs": []}

    if "forage" in ent.modules_actifs():
        d, err = fetch_forage_metrics(ent.forage_enterprise_id, s, e)
        data["forage"] = d
        if err:
            data["erreurs"].append(f"Forage : {err}")

    if "mine" in ent.modules_actifs():
        d, err = fetch_mine_metrics(ent.mine_tenant_id, s, e)
        data["mine"] = d
        if err:
            data["erreurs"].append(f"Mine : {err}")

    # Vue croisée opérationnelle (sans coûts) : production, arrêts, dispo, effectif.
    croise = None
    if data["forage"] or data["mine"]:
        f = data["forage"] or {}
        m = data["mine"] or {}
        croise = {
            "metres": round(f.get("metres_total") or 0, 1),
            "production_t": round(m.get("production_total") or 0, 1),
            "arrets_h": round((f.get("arrets_h_total") or 0) + (m.get("arrets_h_total") or 0), 1),
            "metres_perdus_est": round(f.get("metres_perdus_est_total") or 0, 0),
            "carburant_litres": round((f.get("carburant_litres") or 0)
                                      + (m.get("carburant_litres") or 0), 1),
            "effectif": (f.get("effectif") or 0) + (m.get("effectif") or 0),
            "dispo_pct": f.get("dispo_moyenne_pct"),
        }
    data["croise"] = croise
    return data


@login_required
def rapport_view(request):
    profil = _profil(request)
    if profil is None:
        return render(request, "portal/sans_entreprise.html", status=200)
    start, end = _periode(request)

    # Commentaire éditable (explication des écarts) pour cette période.
    from .models import RapportCommentaire
    commentaire_obj, _ = RapportCommentaire.objects.get_or_create(
        entreprise=profil.entreprise, start=start, end=end)
    if request.method == "POST" and request.POST.get("action") == "commentaire":
        commentaire_obj.texte = (request.POST.get("texte") or "").strip()
        commentaire_obj.save()
        from django.shortcuts import redirect
        return redirect(f"{request.path}?start={start:%Y-%m-%d}&end={end:%Y-%m-%d}")

    data = _collecte(profil, start, end)
    return render(request, "portal/rapport.html", {
        "entreprise": profil.entreprise,
        "start": start.strftime("%Y-%m-%d"),
        "end": end.strftime("%Y-%m-%d"),
        "start_fr": start.strftime("%d/%m/%Y"),
        "end_fr": end.strftime("%d/%m/%Y"),
        "data": data,
        "data_json": json.dumps(data),
        "commentaire": commentaire_obj.texte,
    })


@login_required
def rapport_export_xlsx(request):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    profil = _profil(request)
    if profil is None:
        return HttpResponseBadRequest("Aucune entreprise.")
    start, end = _periode(request)
    data = _collecte(profil, start, end)

    wb = Workbook()
    ws = wb.active
    ws.title = "Synthèse"
    gras = Font(bold=True)
    ws["A1"] = f"Rapport consolidé — {profil.entreprise.nom}"
    ws["A1"].font = gras
    ws["A2"] = f"Période : {start:%d/%m/%Y} au {end:%d/%m/%Y}"
    row = 4

    def bloc(titre, d, colonnes):
        nonlocal row
        ws.cell(row=row, column=1, value=titre).font = gras
        row += 1
        for i, (cle, libelle) in enumerate(colonnes, start=1):
            ws.cell(row=row, column=i, value=libelle).font = gras
        row += 1
        for ligne in (d or {}).get("par_engin", []):
            for i, (cle, _lib) in enumerate(colonnes, start=1):
                ws.cell(row=row, column=i, value=ligne.get(cle))
            row += 1
        row += 1

    if data["forage"]:
        bloc("FORAGE", data["forage"], [
            ("engin", "Foreuse"), ("metres", "Mètres forés"),
            ("rop", "ROP moy."), ("dispo_pct", "Dispo %"),
            ("arrets_h", "Arrêts (h)"), ("metres_perdus_est", "Mètres perdus (est.)"),
        ])
    if data["mine"]:
        bloc("MINE", data["mine"], [
            ("engin", "Engin"), ("production", "Production (t)"),
            ("heures", "Heures"), ("carburant", "Carburant (L)"),
            ("tph", "t/h"), ("lpt", "L/t"),
        ])

    resp = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    nom = f"rapport-{profil.entreprise.slug}-{start:%Y%m%d}-{end:%Y%m%d}.xlsx"
    resp["Content-Disposition"] = f'attachment; filename="{nom}"'
    wb.save(resp)
    return resp


# ==========================================================================
# CONSOLE GESTIONNAIRE (plateforme) — réservée au superuser (toi).
# Créer les clients, cocher leurs modules, et donner les accès, en pages web.
# ==========================================================================
gestionnaire = user_passes_test(lambda u: u.is_superuser, login_url="login")


@gestionnaire
def gestion_clients(request):
    clients = []
    stats = {"total": 0, "actifs": 0, "non_types": 0,
             "ciel_ouvert": 0, "souterrain": 0, "carriere": 0}
    for e in Entreprise.objects.all():
        clients.append({
            "obj": e,
            "offre": _offre_label(e),
            "nb_comptes": e.profils.count(),
        })
        stats["total"] += 1
        if e.active:
            stats["actifs"] += 1
        if e.type_mine in stats:
            stats[e.type_mine] += 1
        else:
            stats["non_types"] += 1
    return render(request, "portal/gestion/clients.html",
                  {"clients": clients, "stats": stats})


@gestionnaire
@require_http_methods(["GET", "POST"])
def gestion_client_edit(request, client_id=None):
    ent = get_object_or_404(Entreprise, pk=client_id) if client_id else None
    erreur = ""
    if request.method == "POST":
        nom = (request.POST.get("nom") or "").strip()
        slug = (request.POST.get("slug") or "").strip() or slugify(nom)
        module_forage = bool(request.POST.get("module_forage"))
        module_mine = bool(request.POST.get("module_mine"))
        module_prestart = bool(request.POST.get("module_prestart"))
        active = bool(request.POST.get("active"))
        forage_id = (request.POST.get("forage_enterprise_id") or "").strip()
        mine_tenant = (request.POST.get("mine_tenant_id") or "").strip()
        type_mine = (request.POST.get("type_mine") or "").strip()
        _types_ok = {c[0] for c in Entreprise.TYPE_MINE_CHOICES}

        def _quantite(cle):
            try:
                return max(0, int((request.POST.get(cle) or "0").strip() or "0"))
            except ValueError:
                return None
        p_engins = _quantite("prestart_max_engins")
        p_tels = _quantite("prestart_max_telephones")
        p_sites = _quantite("prestart_max_sites")
        p_fin_txt = (request.POST.get("prestart_fin") or "").strip()
        try:
            p_fin = date.fromisoformat(p_fin_txt) if p_fin_txt else None
        except ValueError:
            p_fin = False

        if not nom:
            erreur = "Le nom est obligatoire."
        elif None in (p_engins, p_tels, p_sites):
            erreur = "Prestart : les nombres d'engins, de téléphones et de sites doivent être des nombres entiers."
        elif p_fin is False:
            erreur = "Prestart : date de fin d'abonnement invalide."
        elif module_prestart and not (p_engins and p_tels and p_sites):
            erreur = "Prestart : indique le forfait (au moins 1 engin, 1 téléphone et 1 site)."
        elif type_mine not in _types_ok:
            erreur = "Le type de mine (ciel ouvert, souterraine ou carrière) est obligatoire."
        else:
            soucis = []
            try:
                forage_val = int(forage_id) if (module_forage and forage_id) else None
            except ValueError:
                forage_val = None
            mine_val = mine_tenant if (module_mine and mine_tenant) else ""

            # Module coché : on crée l'entreprise dans l'application si besoin, et
            # on propage/synchronise le type de mine (cloisonnement des onglets).
            if module_forage:
                fid, err = creer_entreprise_forage(nom, slug, type_mine)
                if fid is not None:
                    forage_val = int(fid)
                elif forage_val is None:
                    soucis.append(f"Forage ({err})")
            if module_mine:
                tid, err = creer_entreprise_mine(nom, slug, type_mine)
                if tid:
                    mine_val = tid
                elif not mine_val:
                    soucis.append(f"Mine ({err})")

            champs = {
                "nom": nom, "slug": slug, "active": active, "type_mine": type_mine,
                "module_forage": module_forage, "module_mine": module_mine,
                "forage_enterprise_id": forage_val if module_forage else None,
                "mine_tenant_id": mine_val if module_mine else "",
                "module_prestart": module_prestart,
                "prestart_max_engins": p_engins, "prestart_max_telephones": p_tels,
                "prestart_max_sites": p_sites, "prestart_fin": p_fin,
            }

            # Logo de l'entreprise : fichier image -> data URI (base64) stocké en BD.
            if request.POST.get("logo_supprimer"):
                champs["logo"] = ""
            else:
                f = request.FILES.get("logo")
                if f:
                    ctype = (getattr(f, "content_type", "") or "").lower()
                    allowed = {"image/png", "image/jpeg", "image/jpg", "image/gif", "image/webp"}
                    if ctype not in allowed:
                        erreur = "Logo : format non supporté (PNG, JPG, GIF ou WEBP)."
                    elif (getattr(f, "size", 0) or 0) > 2 * 1024 * 1024:
                        erreur = "Logo : fichier trop volumineux (maximum 2 Mo)."
                    else:
                        import base64
                        data = base64.b64encode(f.read()).decode("ascii")
                        champs["logo"] = "data:%s;base64,%s" % (ctype, data)

            if erreur:
                return render(request, "portal/gestion/client_edit.html", {"ent": ent, "erreur": erreur})

            # Prestart : crée ou met à jour l'entreprise avec son forfait (quantités, fin, logo réduit).
            # Décocher le module ne supprime rien : le signal suspend (7 jours de grâce, puis blocage).
            if module_prestart:
                tenant = (ent.prestart_tenant_id if ent and ent.prestart_tenant_id else "") or slug.lower()
                logo_actuel = champs["logo"] if "logo" in champs else (ent.logo if ent else "")
                pid, err = creer_entreprise_prestart(
                    tenant=tenant, nom=nom, logo=logo_actuel, active=active, fin=p_fin,
                    max_engins=p_engins, max_telephones=p_tels, max_sites=p_sites,
                    forage_id=champs.get("forage_enterprise_id"), mine_id=champs.get("mine_tenant_id"),
                )
                if pid:
                    champs["prestart_tenant_id"] = pid
                else:
                    soucis.append(f"Prestart ({err})")
            try:
                if ent:
                    for k, v in champs.items():
                        setattr(ent, k, v)
                    ent.save()
                else:
                    ent = Entreprise.objects.create(**champs)
                if not soucis:
                    return redirect(reverse("gestion_comptes", args=[ent.pk]))
                erreur = ("Entreprise enregistrée, mais la création a échoué dans : "
                          + " ; ".join(soucis)
                          + ". Réessaie (enregistre à nouveau) quand l'application répond.")
            except Exception as e:  # noqa: BLE001
                erreur = f"Enregistrement impossible : {e}"

    usage_prestart = None
    affiches_prestart = None
    if ent and ent.module_prestart and ent.prestart_tenant_id:
        usage_prestart, _err = fetch_prestart_usage(ent.prestart_tenant_id)
        if usage_prestart:
            affiches_prestart, _err = fetch_prestart_affiches(ent.prestart_tenant_id)
    return render(request, "portal/gestion/client_edit.html",
                  {"ent": ent, "erreur": erreur, "usage_prestart": usage_prestart,
                   "affiches_prestart": affiches_prestart})


@gestionnaire
@require_http_methods(["GET", "POST"])
def gestion_comptes(request, client_id):
    ent = get_object_or_404(Entreprise, pk=client_id)
    erreur = ""
    ok = ""
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "supprimer":
            uid = request.POST.get("user_id")
            Profil.objects.filter(entreprise=ent, user_id=uid).delete()
            User.objects.filter(pk=uid, is_superuser=False).delete()
            ok = "Compte supprimé."
        else:
            # Un seul identifiant + un seul mot de passe, créés PARTOUT :
            # dans le portail, et dans chaque application dont le module est actif.
            # Identifiant en minuscules : cohérent avec Forage et la Mine
            # (qui normalisent déjà), et évite les échecs de connexion dus à
            # la majuscule automatique des téléphones.
            username = (request.POST.get("username") or "").strip().lower()
            password = request.POST.get("password") or ""
            # Le premier compte d'une entreprise est administrateur par défaut
            # (sinon personne ne pourrait gérer le personnel ni les comptes).
            _defaut_role = "admin" if not ent.profils.exists() else "membre"
            role_portail = request.POST.get("role_portail") or _defaut_role
            f_role = (request.POST.get("forage_role") or "foreur").strip()
            m_role = (request.POST.get("mine_role") or "Invite").strip()
            existant = User.objects.filter(username__iexact=username).first()
            lie_ici = existant and Profil.objects.filter(user=existant, entreprise=ent).exists()
            if not username or not password:
                erreur = "Identifiant et mot de passe obligatoires."
            elif existant and not lie_ici:
                erreur = "Cet identifiant est déjà utilisé par un autre client."
            else:
                # Création, ou mise à jour si on resaisit le même compte (retry).
                with transaction.atomic():
                    u = existant or User.objects.create(username=username, first_name=username)
                    u.set_password(password)  # bcrypt
                    u.save()
                    Profil.objects.update_or_create(
                        user=u, defaults={
                            "entreprise": ent, "role_portail": role_portail,
                            "forage_username": username if ent.module_forage else "",
                            "forage_role": f_role if ent.module_forage else "",
                            "mine_username": username if ent.module_mine else "",
                            "mine_role": m_role if ent.module_mine else "",
                        },
                    )
                # Création du même compte dans les applications actives.
                faits, soucis = [], []
                if ent.module_forage:
                    o, e = creer_user_forage(ent.forage_enterprise_id, username, password, f_role)
                    (faits if o else soucis).append("Forage" if o else f"Forage ({e})")
                if ent.module_mine:
                    o, e = creer_user_mine(ent.mine_tenant_id, username, password, m_role)
                    (faits if o else soucis).append("Mine" if o else f"Mine ({e})")
                ok = f"Compte « {username} » créé"
                if faits:
                    ok += " — aussi dans : " + ", ".join(faits)
                ok += "."
                if soucis:
                    erreur = ("Compte portail créé, mais échec côté : " + " ; ".join(soucis)
                              + ". Réessaie quand l'application répond (le même formulaire met à jour).")

    comptes = ent.profils.select_related("user").all()
    return render(request, "portal/gestion/comptes.html", {
        "ent": ent, "comptes": comptes, "erreur": erreur, "ok": ok,
        "offre": _offre_label(ent),
    })


@csrf_exempt
@require_http_methods(["POST"])
def service_portal_account(request):
    """Recopie automatique d'un compte créé/modifié dans Forage vers le Portail
    (et, de là, vers la Mine). Appelé par Forage avec la clé de service partagée.

    L'identifiant est relié à l'entreprise du Portail via forage_enterprise_id.
    Best-effort côté appelant : Forage n'échoue jamais si cet appel échoue.
    """
    key = request.headers.get("X-Service-Key", "")
    if not settings.SERVICE_API_KEY or key != settings.SERVICE_API_KEY:
        return JsonResponse({"error": "Clé de service invalide"}, status=401)
    try:
        data = json.loads(request.body or b"{}")
    except Exception:  # noqa: BLE001
        return JsonResponse({"error": "JSON invalide"}, status=400)
    try:
        forage_eid = int(data.get("forageEnterpriseId"))
    except (TypeError, ValueError):
        return JsonResponse({"error": "forageEnterpriseId requis"}, status=400)
    username = (data.get("username") or "").strip().lower()
    password = data.get("password") or ""
    forage_role = (data.get("role") or "foreur").strip()
    if not username or not password:
        return JsonResponse({"error": "username et password requis"}, status=400)

    ent = Entreprise.objects.filter(forage_enterprise_id=forage_eid).first()
    if ent is None:
        return JsonResponse(
            {"error": f"Entreprise Portail introuvable (forage_enterprise_id={forage_eid})"},
            status=404,
        )

    existant = User.objects.filter(username__iexact=username).first()
    # Refuser si l'identifiant appartient déjà à une AUTRE entreprise.
    if (existant
            and not Profil.objects.filter(user=existant, entreprise=ent).exists()
            and Profil.objects.filter(user=existant).exists()):
        return JsonResponse(
            {"error": "Identifiant déjà utilisé par un autre client"}, status=409
        )

    prof = Profil.objects.filter(user=existant).first() if existant else None
    role_portail = prof.role_portail if prof else ("admin" if not ent.profils.exists() else "membre")
    mine_role = (prof.mine_role if (prof and prof.mine_role) else "Invite")
    with transaction.atomic():
        u = existant or User.objects.create(username=username, first_name=username)
        u.set_password(password)
        u.save()
        Profil.objects.update_or_create(
            user=u, defaults={
                "entreprise": ent, "role_portail": role_portail,
                "forage_username": username if ent.module_forage else "",
                "forage_role": forage_role if ent.module_forage else "",
                "mine_username": username if ent.module_mine else "",
                "mine_role": mine_role if ent.module_mine else "",
            },
        )

    # Propagation vers la Mine (best-effort). On ne rappelle PAS Forage (origine).
    mine_ok = None
    if ent.module_mine and ent.mine_tenant_id:
        try:
            o, _e = creer_user_mine(ent.mine_tenant_id, username, password, mine_role)
            mine_ok = bool(o)
        except Exception:  # noqa: BLE001
            mine_ok = False

    return JsonResponse({"ok": True, "username": username, "entreprise": ent.pk, "mine": mine_ok})


# ==========================================================================
# PERSONNEL + POINTAGE — côté entreprise (saisi une seule fois, tous packs)
# ==========================================================================
import calendar as _calendar


def _entreprise_courante(request):
    """L'entreprise du compte connecté ; un superuser peut viser ?entreprise=<id>."""
    profil = _profil(request)
    if profil is not None:
        return profil.entreprise, profil
    if request.user.is_superuser:
        eid = request.GET.get("entreprise") or request.POST.get("entreprise")
        if eid:
            return get_object_or_404(Entreprise, pk=eid), None
    return None, None


def _peut_gerer_personnel(profil):
    # Le personnel est une donnée opérationnelle de l'entreprise.
    # Superuser (profil None) ou administrateur du compte : toujours autorisé.
    # Sinon, on autorise quand même tant qu'aucun administrateur n'a été
    # désigné pour l'entreprise, afin de ne jamais verrouiller une entreprise
    # qui ne dispose que d'un compte « membre ».
    if profil is None:
        return True
    if profil.role_portail == "admin":
        return True
    return not Profil.objects.filter(
        entreprise_id=profil.entreprise_id, role_portail="admin"
    ).exists()


@login_required
@require_http_methods(["GET", "POST"])
def personnel(request):
    ent, profil = _entreprise_courante(request)
    if ent is None:
        return render(request, "portal/sans_entreprise.html", status=200)
    erreur = ""
    ok = ""
    peut_gerer = _peut_gerer_personnel(profil)

    if request.method == "POST":
        if not peut_gerer:
            erreur = "Seul un administrateur du compte peut modifier le personnel."
        else:
            action = request.POST.get("action")
            if action == "supprimer":
                Employe.objects.filter(entreprise=ent, pk=request.POST.get("employe_id")).delete()
                ok = "Employé supprimé."
            elif action == "desactiver":
                Employe.objects.filter(entreprise=ent, pk=request.POST.get("employe_id")).update(actif=False)
                ok = "Employé désactivé."
            elif action == "activer":
                Employe.objects.filter(entreprise=ent, pk=request.POST.get("employe_id")).update(actif=True)
                ok = "Employé réactivé."
            elif action == "empreinte_save":
                emp = Employe.objects.filter(entreprise=ent, pk=request.POST.get("employe_id")).first()
                if emp:
                    tpl = (request.POST.get("empreinte_template") or "").strip()
                    emp.empreinte_template = tpl
                    emp.empreinte_doigt = (request.POST.get("empreinte_doigt") or "").strip()[:30]
                    emp.empreinte_enrolee = bool(tpl)
                    emp.save(update_fields=["empreinte_template", "empreinte_doigt", "empreinte_enrolee"])
                    ok = "Empreinte enregistrée." if tpl else "Empreinte effacée."
            elif action == "empreinte_reset":
                Employe.objects.filter(entreprise=ent, pk=request.POST.get("employe_id")).update(
                    empreinte_template="", empreinte_doigt="", empreinte_enrolee=False)
                ok = "Empreinte supprimée."
            elif action == "config":
                ent.matricule_prefix = (request.POST.get("matricule_prefix") or "").strip()[:20]
                ent.equipes = (request.POST.get("equipes") or "").strip()
                ent.rotations = (request.POST.get("rotations") or "").strip()
                ent.save(update_fields=["matricule_prefix", "equipes", "rotations"])
                ok = "Paramètres du personnel enregistrés."
            elif action == "editer":
                emp = Employe.objects.filter(entreprise=ent, pk=request.POST.get("employe_id")).first()
                if emp:
                    nom = (request.POST.get("nom") or "").strip()
                    if nom:
                        emp.nom = nom
                    emp.matricule = (request.POST.get("matricule") or "").strip()
                    emp.poste = (request.POST.get("poste") or "").strip()
                    emp.equipe = (request.POST.get("equipe") or "").strip()[:60]
                    emp.rotation = (request.POST.get("rotation") or "").strip()[:60]
                    emp.sous_traitant = bool(request.POST.get("sous_traitant"))
                    emp.save()
                    ok = "Employé mis à jour."
            else:
                nom = (request.POST.get("nom") or "").strip()
                if not nom:
                    erreur = "Le nom est obligatoire."
                else:
                    matricule = (request.POST.get("matricule") or "").strip()
                    # Matricule auto : préfixe + compteur zéro-paddé, si laissé vide.
                    if not matricule and ent.matricule_prefix:
                        ent.matricule_seq = (ent.matricule_seq or 0) + 1
                        ent.save(update_fields=["matricule_seq"])
                        matricule = "%s-%04d" % (ent.matricule_prefix, ent.matricule_seq)
                    Employe.objects.create(
                        entreprise=ent, nom=nom, matricule=matricule,
                        poste=(request.POST.get("poste") or "").strip(),
                        equipe=(request.POST.get("equipe") or "").strip()[:60],
                        rotation=(request.POST.get("rotation") or "").strip()[:60],
                        sous_traitant=bool(request.POST.get("sous_traitant")),
                    )
                    ok = f"Employé « {nom} » ajouté."

    equipes_list = [l.strip() for l in (ent.equipes or "").splitlines() if l.strip()]
    rotations_list = [l.strip() for l in (ent.rotations or "").splitlines() if l.strip()]
    next_matricule = ""
    if ent.matricule_prefix:
        next_matricule = "%s-%04d" % (ent.matricule_prefix, (ent.matricule_seq or 0) + 1)
    employes = ent.employes.all().order_by("equipe", "rotation", "nom")
    return render(request, "portal/pointage/personnel.html", {
        "entreprise": ent, "employes": employes, "erreur": erreur, "ok": ok,
        "peut_gerer": peut_gerer, "postes_suggeres": Employe.POSTES_SUGGERES,
        "equipes_list": equipes_list, "rotations_list": rotations_list,
        "next_matricule": next_matricule,
    })


def _parse_date(s, defaut):
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return defaut


@login_required
@require_http_methods(["GET", "POST"])
def pointage(request):
    ent, profil = _entreprise_courante(request)
    if ent is None:
        return render(request, "portal/sans_entreprise.html", status=200)
    jour = _parse_date(request.GET.get("date") or request.POST.get("date"), date.today())
    ok = ""

    employes = list(ent.employes.filter(actif=True))
    if request.method == "POST":
        for e in employes:
            statut = request.POST.get(f"statut_{e.id}")
            if not statut:
                continue
            poste = request.POST.get(f"poste_{e.id}", "")
            heures_raw = (request.POST.get(f"heures_{e.id}") or "0").replace(",", ".")
            try:
                heures = float(heures_raw)
            except ValueError:
                heures = 0
            note = (request.POST.get(f"note_{e.id}") or "").strip()
            Pointage.objects.update_or_create(
                employe=e, date=jour,
                defaults={"entreprise": ent, "statut": statut, "poste": poste,
                          "heures": heures, "note": note},
            )
        ok = f"Pointage du {jour:%d/%m/%Y} enregistré."

    existants = {p.employe_id: p for p in Pointage.objects.filter(entreprise=ent, date=jour)}
    lignes = []
    for e in employes:
        p = existants.get(e.id)
        lignes.append({
            "e": e,
            "statut": p.statut if p else "present",
            "poste": p.poste if p else "",
            "heures": (f"{p.heures:.2f}" if p else ""),
            "note": p.note if p else "",
        })
    return render(request, "portal/pointage/pointage.html", {
        "entreprise": ent, "lignes": lignes, "ok": ok,
        "date": jour.strftime("%Y-%m-%d"), "date_fr": jour.strftime("%d/%m/%Y"),
        "statuts": Pointage.STATUTS, "postes": Pointage.POSTES,
    })


@login_required
def pointage_recap(request):
    ent, profil = _entreprise_courante(request)
    if ent is None:
        return render(request, "portal/sans_entreprise.html", status=200)
    today = date.today()
    try:
        annee, mois = (request.GET.get("mois") or today.strftime("%Y-%m")).split("-")
        annee, mois = int(annee), int(mois)
    except (ValueError, TypeError):
        annee, mois = today.year, today.month
    debut = date(annee, mois, 1)
    fin = date(annee, mois, _calendar.monthrange(annee, mois)[1])

    pts = Pointage.objects.filter(entreprise=ent, date__gte=debut, date__lte=fin).select_related("employe")
    par_emp = {}
    for p in pts:
        r = par_emp.setdefault(p.employe_id, {
            "employe": p.employe, "present": 0, "absent": 0, "conge": 0,
            "repos": 0, "maladie": 0, "heures": 0.0,
        })
        if p.statut in r:
            r[p.statut] += 1
        r["heures"] += float(p.heures or 0)
    lignes = sorted(par_emp.values(), key=lambda x: x["employe"].nom)
    for r in lignes:
        r["heures"] = round(r["heures"], 1)

    return render(request, "portal/pointage/recap.html", {
        "entreprise": ent, "lignes": lignes,
        "mois": f"{annee:04d}-{mois:02d}",
        "mois_fr": debut.strftime("%m/%Y"),
    })


# ---------------------------------------------------------------------------
# SUIVI DU PLAN — consolidation Forage + Mine (planifié vs réel)

def _plan_progress(plan, actuals):
    """Progression mensuelle planifié vs réel pour l'affichage consolidé."""
    from datetime import date, timedelta
    if not plan:
        return None

    def pd(s):
        try:
            p = str(s)[:10].split("-")
            return date(int(p[0]), int(p[1]), int(p[2]))
        except (ValueError, IndexError, TypeError):
            return None

    actuals = actuals or {}

    def sum_range(a, b):
        da, db = pd(a), pd(b)
        if not da or not db:
            return 0.0
        tot = 0.0
        for k, v in actuals.items():
            dk = pd(k)
            if dk and da <= dk <= db:
                try:
                    tot += float(v or 0)
                except (ValueError, TypeError):
                    pass
        return tot

    months = plan.get("months") or []
    today = date.today()
    total_target = float(plan.get("totalTarget") or 0) or sum(float(m.get("target") or 0) for m in months)
    cum_plan = cum_act = cum_plan_td = cum_act_td = 0.0
    rows = []
    for m in months:
        tgt = float(m.get("target") or 0)
        act = sum_range(m.get("start"), m.get("end"))
        cum_plan += tgt
        cum_act += act
        pe, ps = pd(m.get("end")), pd(m.get("start"))
        ended = bool(pe and pe < today)
        ongoing = bool(ps and ps <= today and pe and pe >= today)
        if ended or ongoing:
            cum_plan_td += tgt
            cum_act_td += act
        rows.append({
            "label": m.get("label"), "start": m.get("start"), "end": m.get("end"),
            "target": round(tgt, 1), "actual": round(act, 1), "ecart": round(act - tgt, 1),
            "cum_plan": round(cum_plan, 1), "cum_act": round(cum_act, 1),
            "ended": ended, "ongoing": ongoing,
        })

    pct = (cum_act / total_target * 100) if total_target > 0 else 0
    ecart = cum_act_td - cum_plan_td
    ecart_pct = (ecart / cum_plan_td * 100) if cum_plan_td > 0 else 0
    s0, e0 = pd(plan.get("startDate")), pd(plan.get("endDate"))
    proj, rate = "—", 0.0
    if s0:
        elapsed_end = today if (not e0 or today < e0) else e0
        days = max(1, (elapsed_end - s0).days + 1)
        rate = cum_act / days
        if rate > 0 and total_target > cum_act:
            proj = (today + timedelta(days=int((total_target - cum_act) / rate) + 1)).strftime("%d/%m/%Y")
        elif total_target > 0 and cum_act >= total_target:
            proj = "Objectif atteint"

    return {
        "label": plan.get("label"), "unit": plan.get("unit") or "",
        "total_target": round(total_target, 1), "cum_act": round(cum_act, 1),
        "pct": round(pct), "ecart": round(ecart, 1), "ecart_pct": round(ecart_pct),
        "late": ecart < 0 and abs(ecart_pct) >= 5, "rate": round(rate, 1),
        "proj_end": proj, "end_date": plan.get("endDate") or "",
        "rows": rows,
        "chart": {
            "labels": [r["label"] for r in rows],
            "plan": [r["cum_plan"] for r in rows],
            "act": [r["cum_act"] if (r["ended"] or r["ongoing"]) else None for r in rows],
        },
    }


@login_required
def besoins_view(request):
    """Vue consolidée des expressions de besoin (Forage + Mine)."""
    profil = _profil(request)
    if profil is None:
        return render(request, "portal/sans_entreprise.html", status=200)
    ent = profil.entreprise
    items = []
    erreurs = []
    _STAT = {"nouveau": "Nouveau", "assigne": "Alloué", "traite": "Exécuté",
             "verifie": "Vérifié", "valide": "Validé", "rejete": "Rejeté"}
    if ent.module_forage and ent.forage_enterprise_id is not None:
        res, err = fetch_forage_besoins(ent.forage_enterprise_id)
        if err:
            erreurs.append(f"Forage : {err}")
        elif res:
            for b in res.get("besoins", []):
                b["src"] = "Forage"
                items.append(b)
    if ent.module_mine and ent.mine_tenant_id:
        res, err = fetch_mine_besoins(ent.mine_tenant_id)
        if err:
            erreurs.append(f"Mine : {err}")
        elif res:
            for b in res.get("besoins", []):
                b["src"] = "Mine"
                items.append(b)
    for b in items:
        b["statut_label"] = _STAT.get(b.get("statut"), b.get("statut"))
        b["is_open"] = b.get("statut") not in ("valide", "rejete")
        b["nb_att"] = len(b.get("attachments") or [])
    items.sort(key=lambda b: str(b.get("createdAt") or ""), reverse=True)
    return render(request, "portal/besoins.html", {
        "entreprise": ent, "items": items,
        "nb_open": sum(1 for b in items if b["is_open"]), "erreurs": erreurs,
    })


@login_required
def soustraitants_view(request):
    """Vue consolidée de l'état de paiement des sous-traitants (Forage + Mine)."""
    import re as _re
    from datetime import datetime as _dt
    profil = _profil(request)
    if profil is None:
        return render(request, "portal/sans_entreprise.html", status=200)
    ent = profil.entreprise
    period = str(request.GET.get("period") or "")[:7]
    if not _re.match(r"^\d{4}-\d{2}$", period):
        period = _dt.now().strftime("%Y-%m")

    erreurs = []
    rows = []  # lignes par sous-traitant, avec la source (module)
    tot = {"gross": 0.0, "subBack": 0.0, "net": 0.0, "entBack": 0.0, "costs": 0.0}

    def _accumule(res, src):
        for s in res.get("subcontractors", []):
            rows.append({"src": src, "name": s.get("name"),
                         "gross": s.get("gross") or 0, "backCharges": s.get("backCharges") or 0,
                         "net": s.get("net") or 0})
        t = res.get("totals", {})
        tot["gross"] += t.get("gross") or 0
        tot["subBack"] += t.get("subcontractorBackCharges") or 0
        tot["net"] += t.get("netToPay") or 0
        tot["entBack"] += t.get("enterpriseBackCharges") or 0
        tot["costs"] += t.get("totalCosts") or 0

    if ent.module_forage and ent.forage_enterprise_id is not None:
        res, err = fetch_forage_soustraitants(ent.forage_enterprise_id, period)
        if err:
            erreurs.append(f"Forage : {err}")
        elif res:
            _accumule(res, "Forage")
    if ent.module_mine and ent.mine_tenant_id:
        res, err = fetch_mine_soustraitants(ent.mine_tenant_id, period)
        if err:
            erreurs.append(f"Mine : {err}")
        elif res:
            _accumule(res, "Mine")

    rows.sort(key=lambda r: r["net"], reverse=True)
    return render(request, "portal/soustraitants.html", {
        "entreprise": ent, "period": period, "rows": rows, "tot": tot, "erreurs": erreurs,
    })


@login_required
def suivi_plan_view(request):
    profil = _profil(request)
    if profil is None:
        return render(request, "portal/sans_entreprise.html", status=200)
    ent = profil.entreprise
    forage_prog = mine_prog = None
    erreurs = []
    if ent.module_forage and ent.forage_enterprise_id is not None:
        res, err = fetch_forage_plan(ent.forage_enterprise_id)
        if err:
            erreurs.append(f"Forage : {err}")
        elif res:
            forage_prog = _plan_progress(res.get("plan"), res.get("actualsByDate"))
    if ent.module_mine and ent.mine_tenant_id:
        res, err = fetch_mine_plan(ent.mine_tenant_id)
        if err:
            erreurs.append(f"Mine : {err}")
        elif res:
            mine_prog = _plan_progress(res.get("plan"), res.get("actualsByDate"))
    sections = []
    if forage_prog:
        sections.append({"key": "forage", "titre": "Forage (mètres)", "prog": forage_prog})
    if mine_prog:
        sections.append({"key": "mine", "titre": "Mine (tonnes)", "prog": mine_prog})
    return render(request, "portal/suivi_plan.html", {
        "entreprise": ent,
        "forage": forage_prog,
        "mine": mine_prog,
        "sections": sections,
        "forage_chart_json": json.dumps(forage_prog["chart"]) if forage_prog else "null",
        "mine_chart_json": json.dumps(mine_prog["chart"]) if mine_prog else "null",
        "erreurs": erreurs,
    })


# ===========================================================================
# VUE DU POSTE (direction) : mine et forage côte à côte pour un même poste
# ===========================================================================
_POSTES = {"day": "Jour", "night": "Nuit"}


def _cle_pattern(v):
    return "".join(str(v or "").upper().split())


def _cle_lieu(v):
    return " ".join(str(v or "").lower().split())


def _conflits_poste(mine, forages):
    """Compare les positions des foreuses au programme de la mine (même poste).

    critique  : une foreuse est sur un pattern prévu au tir ;
    critique  : une foreuse et une pelle/un engin auxiliaire sont sur le même pattern ;
    attention : une foreuse et une pelle sont sur le même emplacement (gradin / front).
    Seuls les programmes publiés et les affectations non annulées sont comparés.
    """
    lignes = []
    for prog in (mine or {}).get("programmes") or []:
        lignes += [l for l in prog.get("lignes") or [] if l.get("statut") != "annule"]
    out = []
    for f in forages:
        for pos in f["data"].get("positions") or []:
            if pos.get("type") != "forage" or pos.get("statut") in ("done", "skipped"):
                continue
            pat, lieu = _cle_pattern(pos.get("pattern")), _cle_lieu(pos.get("emplacement"))
            qui = f"{pos.get('foreuse')} ({f['nom']})"
            for l in lignes:
                lpat, llieu = _cle_pattern(l.get("pattern")), _cle_lieu(l.get("emplacement"))
                if l.get("categorie") == "tir" and pat and pat == lpat:
                    out.append({"niveau": "critique", "texte": f"{qui} est positionnée sur le pattern {pos.get('pattern')}, "
                                f"prévu au tir{(' à ' + l['heure']) if l.get('heure') else ''} pendant ce poste."})
                elif l.get("categorie") in ("chargement", "auxiliaire") and pat and pat == lpat:
                    out.append({"niveau": "critique", "texte": f"{qui} et {l.get('engin')} sont prévues sur le même pattern "
                                f"{pos.get('pattern')}."})
                elif l.get("categorie") == "chargement" and lieu and lieu == llieu:
                    out.append({"niveau": "attention", "texte": f"{qui} et la pelle {l.get('engin')} travaillent au même endroit "
                                f"({pos.get('emplacement')})."})
    return out


def _code_partage():
    import secrets
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    while True:
        code = "GE-" + "".join(secrets.choice(alphabet) for _ in range(8))
        if not PartagePoste.objects.filter(code=code).exists():
            return code


def _gerer_partage(request, ent, profil):
    """Actions du formulaire de partage (réservées à l'administrateur du compte)."""
    from django.utils import timezone
    if profil.role_portail != "admin":
        return "Seul l'administrateur du compte peut gérer les partages."
    action = request.POST.get("action")
    if action == "creer":
        if not (ent.module_forage and ent.forage_enterprise_id is not None):
            return "Il faut le module Forage pour partager l'avancement du forage."
        PartagePoste.objects.create(foreur=ent, code=_code_partage())
        return None
    if action == "accepter":
        code = (request.POST.get("code") or "").strip().upper()
        part = PartagePoste.objects.filter(code=code, actif=True).first()
        if part is None:
            return "Code inconnu ou désactivé."
        if part.foreur_id == ent.id:
            return "Ce code est le vôtre : donnez-le à la mine cliente."
        if part.mine_id and part.mine_id != ent.id:
            return "Ce code a déjà été utilisé par une autre entreprise."
        part.mine = ent
        part.accepte_le = timezone.now()
        part.save(update_fields=["mine", "accepte_le"])
        return None
    if action == "arreter":
        part = PartagePoste.objects.filter(id=request.POST.get("id")).first()
        if part and (part.foreur_id == ent.id or part.mine_id == ent.id):
            part.actif = False
            part.save(update_fields=["actif"])
            return None
        return "Partage introuvable."
    return "Action inconnue."


@login_required
def poste_view(request):
    profil = _profil(request)
    if profil is None:
        return render(request, "portal/sans_entreprise.html", status=200)
    ent = profil.entreprise

    message = None
    if request.method == "POST":
        message = _gerer_partage(request, ent, profil)
        if message is None:
            return redirect(f"{reverse('poste')}?{request.GET.urlencode()}")

    jour = request.GET.get("date") or date.today().isoformat()
    try:
        date.fromisoformat(jour)
    except ValueError:
        jour = date.today().isoformat()
    poste = request.GET.get("poste") if request.GET.get("poste") in _POSTES else "day"

    erreurs = []
    mine = None
    if ent.module_mine and ent.mine_tenant_id:
        mine, err = fetch_mine_poste(ent.mine_tenant_id, jour, poste)
        if err:
            erreurs.append(f"Mine : {err}")

    # Forage : celui de l'entreprise elle-même, plus celui des foreurs qui
    # partagent leur avancement avec elle (entreprises différentes).
    forages = []
    sources = []
    if ent.module_forage and ent.forage_enterprise_id is not None:
        sources.append((ent.nom, ent.forage_enterprise_id))
    for part in PartagePoste.objects.filter(mine=ent, actif=True).select_related("foreur"):
        f = part.foreur
        if f.module_forage and f.forage_enterprise_id is not None and f.id != ent.id:
            sources.append((f.nom, f.forage_enterprise_id))
    for nom, eid in sources:
        res, err = fetch_forage_poste(eid, jour, poste)
        if err:
            erreurs.append(f"Forage ({nom}) : {err}")
        elif res:
            t = res.get("totaux") or {}
            obj = t.get("objectif_m") or 0
            res["pct"] = round(100 * (t.get("realise_m") or 0) / obj) if obj else None
            # Rattache le réalisé (saisie journalière) à chaque position planifiée.
            reel = {f.get("foreuse"): f for f in (res.get("foreuses") or [])}
            vus = set()
            for pos in res.get("positions") or []:
                f = reel.get(pos.get("foreuse")) or {}
                premier = pos.get("type") == "forage" and pos.get("foreuse") not in vus
                pos["realise_m"] = f.get("realise_m") if premier else None
                pos["trous_faits"] = f.get("trous") if premier else None
                if pos.get("type") == "forage":
                    vus.add(pos.get("foreuse"))
            res["hors_programme"] = [f for f in (res.get("foreuses") or [])
                                     if f.get("postes") and f.get("foreuse") not in vus]
            # Pannes sans tâche de maintenance dans le programme de poste.
            en_rep = {p.get("foreuse") for p in res.get("positions") or [] if p.get("type") == "maintenance"
                      and p.get("statut") != "skipped"}
            res["sans_reparation"] = sorted({x.get("foreuse") for x in res.get("pannes") or []}
                                            .union(res.get("en_maintenance") or []) - en_rep)
            forages.append({"nom": nom, "data": res})

    conflits = _conflits_poste(mine, forages)
    for prog in (mine or {}).get("programmes") or []:
        conflits += [dict(c, texte="Mine : " + c.get("texte", "")) for c in prog.get("conflits") or []]
        for e in prog.get("pannes_sans_reparation") or []:
            conflits.append({"niveau": "attention", "texte": f"Mine : {e} est en panne sans programme de réparation."})
    for f in forages:
        for e in f["data"].get("sans_reparation") or []:
            conflits.append({"niveau": "attention",
                             "texte": f"Forage : {e} ({f['nom']}) est en panne ou en maintenance sans tâche de réparation au programme."})
    conflits.sort(key=lambda c: c.get("niveau") != "critique")

    return render(request, "portal/poste.html", {
        "conflits": conflits,
        "entreprise": ent,
        "jour": jour,
        "poste": poste,
        "postes": _POSTES,
        "mine": mine,
        "forages": forages,
        "erreurs": erreurs,
        "message": message,
        "est_admin": profil.role_portail == "admin",
        "partages_donnes": PartagePoste.objects.filter(foreur=ent).select_related("mine"),
        "partages_recus": PartagePoste.objects.filter(mine=ent).select_related("foreur"),
        "a_forage": ent.module_forage and ent.forage_enterprise_id is not None,
    })


# ===========================================================================
# FACTURATION DES CLIENTS (comptabilité GOOD ENGINEERS) — réservé gestionnaire
# ===========================================================================
_MOYENS_PAIEMENT = Paiement.MOYENS


def _ensure_tarifs():
    """Garantit l'existence d'un tarif par module (prix 0 par défaut, à régler)."""
    for code, lib in ModuleTarif.MODULES:
        ModuleTarif.objects.get_or_create(code=code, defaults={"libelle": lib, "prix_mensuel": 0})


def _modules_actifs_codes(entreprise):
    codes = []
    if entreprise.module_forage:
        codes.append("forage")
    if entreprise.module_mine:
        codes.append("mine")
    if entreprise.module_prestart:
        codes.append("prestart")
    return codes


def _lignes_module(entreprise, code, tarif, periode):
    """Lignes de facture d'un module : (libellé, montant). Prestart : forfait + quantités souscrites."""
    from decimal import Decimal
    lignes = []
    if tarif.prix_mensuel:
        lignes.append((f"Abonnement {tarif.libelle} — {periode}", tarif.prix_mensuel))
    if code == "prestart":
        for n, prix, nom in (
            (entreprise.prestart_max_engins, tarif.prix_par_engin, "engin"),
            (entreprise.prestart_max_telephones, tarif.prix_par_telephone, "téléphone"),
            (entreprise.prestart_max_sites, tarif.prix_par_site, "site"),
        ):
            if n and prix:
                lignes.append((f"{tarif.libelle} — {n} {nom}{'s' if n > 1 else ''} × {prix:,.0f}".replace(",", " ")
                               + f" — {periode}", prix * n))
    if not lignes:
        lignes.append((f"Abonnement {tarif.libelle} — {periode}", Decimal("0")))
    return lignes


def _montant_attendu(entreprise, tarifs):
    """Montant mensuel attendu = somme des lignes des modules actifs."""
    from decimal import Decimal
    total = Decimal("0")
    for code in _modules_actifs_codes(entreprise):
        t = tarifs.get(code)
        if t and t.actif:
            total += sum((m for _l, m in _lignes_module(entreprise, code, t, "")), Decimal("0"))
    return total


def _numero_facture():
    annee = date.today().year
    n = Facture.objects.filter(numero__startswith=f"FAC-{annee}-").count() + 1
    while Facture.objects.filter(numero=f"FAC-{annee}-{n:04d}").exists():
        n += 1
    return f"FAC-{annee}-{n:04d}"


@gestionnaire
def facturation(request):
    from decimal import Decimal
    _ensure_tarifs()
    tarifs = {t.code: t for t in ModuleTarif.objects.all()}
    periode = (request.GET.get("periode") or date.today().strftime("%Y-%m")).strip()

    # Revenu mensuel récurrent attendu (toutes entreprises actives).
    mrr = Decimal("0")
    lignes_ent = []
    factures_periode = {f.entreprise_id: f for f in Facture.objects.filter(periode=periode)}
    for e in Entreprise.objects.filter(active=True).order_by("nom"):
        att = _montant_attendu(e, tarifs)
        mrr += att
        lignes_ent.append({
            "ent": e, "attendu": att,
            "modules": _modules_actifs_codes(e),
            "facture": factures_periode.get(e.id),
        })

    # Totaux de la période.
    facs = list(Facture.objects.filter(periode=periode).prefetch_related("lignes", "paiements"))
    total_facture = sum((f.total() for f in facs), Decimal("0"))
    total_encaisse = sum((f.paye() for f in facs), Decimal("0"))
    # Impayés : reste dû sur toutes les factures émises (toutes périodes).
    impayes = Decimal("0")
    for f in Facture.objects.exclude(statut="brouillon").prefetch_related("lignes", "paiements"):
        impayes += max(f.reste(), Decimal("0"))

    recentes = Facture.objects.select_related("entreprise").prefetch_related("lignes", "paiements")[:40]
    recentes_rows = [{"f": f, "total": f.total(), "paye": f.paye(), "reste": f.reste()} for f in recentes]

    ctx = {
        "periode": periode, "mrr": mrr, "devise": "XOF",
        "total_facture": total_facture, "total_encaisse": total_encaisse, "impayes": impayes,
        "lignes_ent": lignes_ent, "recentes": recentes_rows,
        "nb_factures_periode": len(facs),
    }
    return render(request, "portal/gestion/facturation.html", ctx)


@gestionnaire
def facturation_tarifs(request):
    _ensure_tarifs()
    if request.method == "POST":
        for t in ModuleTarif.objects.all():
            val = (request.POST.get(f"prix_{t.code}") or "").strip()
            lib = (request.POST.get(f"libelle_{t.code}") or "").strip()
            dev = (request.POST.get(f"devise_{t.code}") or "XOF").strip() or "XOF"
            actif = bool(request.POST.get(f"actif_{t.code}"))
            try:
                from decimal import Decimal
                t.prix_mensuel = Decimal(val or "0")
            except Exception:  # noqa: BLE001
                pass
            for champ in ("prix_par_engin", "prix_par_telephone", "prix_par_site"):
                brut = request.POST.get(f"{champ}_{t.code}")
                if brut is not None:
                    try:
                        from decimal import Decimal
                        setattr(t, champ, max(Decimal(brut.strip() or "0"), Decimal("0")))
                    except Exception:  # noqa: BLE001
                        pass
            if lib:
                t.libelle = lib
            t.devise = dev
            t.actif = actif
            t.save()
        return redirect(reverse("facturation_tarifs"))
    return render(request, "portal/gestion/facturation_tarifs.html",
                  {"tarifs": ModuleTarif.objects.all()})


@gestionnaire
@require_http_methods(["POST"])
def facture_nouvelle(request):
    from decimal import Decimal
    _ensure_tarifs()
    tarifs = {t.code: t for t in ModuleTarif.objects.all()}
    ent = get_object_or_404(Entreprise, pk=request.POST.get("entreprise_id"))
    periode = (request.POST.get("periode") or date.today().strftime("%Y-%m")).strip()

    if Facture.objects.filter(entreprise=ent, periode=periode).exists():
        return redirect(f"{reverse('facturation')}?periode={periode}")

    codes = _modules_actifs_codes(ent)
    if not codes:
        return redirect(f"{reverse('facturation')}?periode={periode}")

    with transaction.atomic():
        fac = Facture.objects.create(
            entreprise=ent, numero=_numero_facture(), periode=periode,
            date_emission=date.today(), devise="XOF", statut="emise",
        )
        for code in codes:
            t = tarifs.get(code)
            if t and t.actif:
                for libelle, montant in _lignes_module(ent, code, t, periode):
                    FactureLigne.objects.create(
                        facture=fac, libelle=libelle[:120], module_code=code,
                        montant=montant or Decimal("0"),
                    )
        fac.maj_statut()
    return redirect(reverse("facture_detail", args=[fac.pk]))


@gestionnaire
def facture_detail(request, facture_id):
    from decimal import Decimal
    fac = get_object_or_404(Facture.objects.select_related("entreprise"), pk=facture_id)
    message = None
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "paiement":
            try:
                montant = Decimal((request.POST.get("montant") or "0").strip() or "0")
            except Exception:  # noqa: BLE001
                montant = Decimal("0")
            if montant > 0:
                Paiement.objects.create(
                    facture=fac,
                    date=(request.POST.get("date") or date.today().isoformat()),
                    montant=montant,
                    moyen=(request.POST.get("moyen") or "virement"),
                    reference=(request.POST.get("reference") or "").strip(),
                    note=(request.POST.get("note") or "").strip(),
                )
                fac.maj_statut()
                message = "Paiement enregistré."
            else:
                message = "Montant de paiement invalide."
        elif action == "del_paiement":
            Paiement.objects.filter(pk=request.POST.get("paiement_id"), facture=fac).delete()
            fac.maj_statut()
            message = "Paiement supprimé."
        elif action == "statut":
            st = request.POST.get("statut")
            if st in dict(Facture.STATUTS):
                fac.statut = st
                fac.save(update_fields=["statut"])
                if st != "brouillon":
                    fac.maj_statut()
            message = "Statut mis à jour."
        elif action == "supprimer":
            fac.delete()
            return redirect(reverse("facturation"))

    ctx = {
        "f": fac, "message": message,
        "lignes": fac.lignes.all(), "paiements": fac.paiements.all(),
        "total": fac.total(), "paye": fac.paye(), "reste": fac.reste(),
        "moyens": _MOYENS_PAIEMENT, "statuts": Facture.STATUTS,
        "today": date.today().isoformat(),
    }
    return render(request, "portal/gestion/facture_detail.html", ctx)
