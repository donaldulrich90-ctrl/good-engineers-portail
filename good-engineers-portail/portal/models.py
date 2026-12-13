"""Modèles du portail : entreprises clientes, modules activés, et le lien
entre un compte du portail et son identité dans chaque application.

Le portail ne duplique AUCUNE donnée métier. Il ne connaît que :
  - quelles entreprises existent et quels modules elles ont souscrits ;
  - comment une entreprise s'appelle côté Forage (enterpriseId entier) et
    côté Mine (identifiant de tenant texte) ;
  - comment un utilisateur s'appelle et quel rôle il a dans chaque module.
"""
from django.conf import settings
from django.db import models


class Entreprise(models.Model):
    """Un client. Porte les cases « modules » et le mapping vers les apps."""

    TYPE_MINE_CHOICES = [
        ("ciel_ouvert", "Mine à ciel ouvert"),
        ("souterrain", "Mine souterraine"),
        ("carriere", "Carrière"),
    ]

    nom = models.CharField("nom", max_length=200)
    slug = models.SlugField("slug", unique=True)
    active = models.BooleanField("entreprise active", default=True)

    # Type de mine : détermine l'environnement (onglets) visible dans chaque
    # application. Une entreprise « ciel ouvert » ne voit ni le souterrain ni
    # la carrière, et réciproquement. Propagé à Forage et Mine à la création.
    type_mine = models.CharField(
        "type de mine", max_length=20, blank=True, default="",
        choices=TYPE_MINE_CHOICES,
    )

    # --- Modules souscrits (les « cases à cocher ») ---------------------
    module_forage = models.BooleanField("module Forage", default=False)
    module_mine = models.BooleanField("module Mine", default=False)
    module_prestart = models.BooleanField("module Prestart", default=False)

    # --- Mapping vers chaque application --------------------------------
    # Forage (DRILLING-GE) identifie l'entreprise par un entier (enterprises.id).
    forage_enterprise_id = models.IntegerField(
        "enterpriseId côté Forage", null=True, blank=True,
        help_text="L'id de l'entreprise dans la base de DRILLING-GE.",
    )
    # Mine (GEMINING-1) identifie l'entreprise par un identifiant de tenant.
    mine_tenant_id = models.CharField(
        "tenant côté Mine", max_length=120, blank=True, default="",
        help_text="L'identifiant de tenant dans GOOD ENGINEERS OS (ex: 'default' ou un slug).",
    )

    # Prestart (fiches pré-démarrage) identifie l'entreprise par un identifiant texte (le slug).
    prestart_tenant_id = models.CharField(
        "entreprise côté Prestart", max_length=64, blank=True, default="",
        help_text="L'identifiant de l'entreprise dans le Prestart (créé automatiquement).",
    )
    # Forfait Prestart : quantités souscrites (le Prestart bloque au-delà) et fin d'abonnement
    # (après la fin : 7 jours de grâce avec avertissement, puis blocage).
    prestart_max_engins = models.PositiveIntegerField("Prestart : engins", default=0)
    prestart_max_telephones = models.PositiveIntegerField("Prestart : téléphones", default=0)
    prestart_max_sites = models.PositiveIntegerField("Prestart : sites", default=0)
    prestart_fin = models.DateField("Prestart : fin de l'abonnement", null=True, blank=True)

    # Logo de l'entreprise abonnée (data URI base64), affiché sur la page d'accueil.
    logo = models.TextField("logo (data URI)", blank=True, default="")

    # --- Personnel : numérotation des matricules + listes équipe/rotation ---
    matricule_prefix = models.CharField("préfixe matricule", max_length=20, blank=True, default="")
    matricule_seq = models.IntegerField("compteur matricule", default=0)
    equipes = models.TextField("équipes (une par ligne)", blank=True, default="")
    rotations = models.TextField("rotations (une par ligne)", blank=True, default="")

    cree_le = models.DateTimeField(auto_now_add=True)
    maj_le = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "entreprise"
        verbose_name_plural = "entreprises"
        ordering = ["nom"]

    def __str__(self):
        return self.nom

    def modules_actifs(self):
        """Liste des modules réellement utilisables (souscrits + mappés)."""
        mods = []
        if self.module_forage and self.forage_enterprise_id is not None:
            mods.append("forage")
        if self.module_mine and self.mine_tenant_id:
            mods.append("mine")
        if self.module_prestart and self.prestart_tenant_id:
            mods.append("prestart")
        return mods


class Profil(models.Model):
    """Étend le compte Django avec l'entreprise et l'identité par module.

    Le username et le rôle peuvent différer d'un module à l'autre : on les
    stocke donc séparément. Laisser vide un couple username/rôle revient à
    refuser l'accès de cet utilisateur à ce module.
    """

    ROLE_PORTAIL = [
        ("admin", "Administrateur du compte client"),
        ("membre", "Membre"),
    ]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profil"
    )
    entreprise = models.ForeignKey(
        Entreprise, on_delete=models.CASCADE, related_name="profils"
    )
    role_portail = models.CharField(max_length=20, choices=ROLE_PORTAIL, default="membre")

    # Identité dans le module Forage.
    forage_username = models.CharField(max_length=120, blank=True, default="")
    forage_role = models.CharField(max_length=60, blank=True, default="")

    # Identité dans le module Mine.
    mine_username = models.CharField(max_length=120, blank=True, default="")
    mine_role = models.CharField(max_length=60, blank=True, default="")

    class Meta:
        verbose_name = "profil"
        verbose_name_plural = "profils"

    def __str__(self):
        return f"{self.user.username} — {self.entreprise.nom}"

    def peut_acceder(self, module: str) -> bool:
        if module not in self.entreprise.modules_actifs():
            return False
        if module == "forage":
            return bool(self.forage_username)
        if module == "mine":
            return bool(self.mine_username)
        if module == "prestart":
            # Tous les comptes de l'entreprise ouvrent l'espace chef du Prestart ;
            # seul l'administrateur du compte client y gère engins, téléphones et sites.
            return True
        return False

    def identite_module(self, module: str):
        """(username, role, ent_id) à injecter dans le jeton SSO du module."""
        if module == "forage":
            return self.forage_username, (self.forage_role or "foreur"), self.entreprise.forage_enterprise_id
        if module == "mine":
            return self.mine_username, (self.mine_role or "Invite"), self.entreprise.mine_tenant_id
        if module == "prestart":
            role = "admin" if self.role_portail == "admin" else "chef"
            return self.user.username, role, self.entreprise.prestart_tenant_id
        return None, None, None


class JetonConsomme(models.Model):
    """Trace les jti déjà émis (anti-rejeu, côté portail — journal)."""

    jti = models.CharField(max_length=64, unique=True)
    module = models.CharField(max_length=20)
    username = models.CharField(max_length=120)
    emis_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "jeton SSO émis"
        verbose_name_plural = "jetons SSO émis"
        ordering = ["-emis_le"]

    def __str__(self):
        return f"{self.jti[:8]}… → {self.module}"


# ==========================================================================
# PERSONNEL + POINTAGE — partagés au niveau de l'entreprise (saisis une
# seule fois, quel que soit le pack souscrit : Forage, Mine ou Suite).
# ==========================================================================
class Employe(models.Model):
    """Membre du personnel d'une entreprise (pas forcément un compte de connexion)."""

    # Intitulés de poste suggérés pour une société minière (liste modifiable :
    # le champ reste libre). Regroupés par domaine.
    POSTES_SUGGERES = [
        # Direction & administration
        "Directeur général",
        "Directeur d'exploitation",
        "Directeur technique",
        "Directeur administratif et financier (DAF)",
        "Responsable administratif",
        "Responsable des ressources humaines",
        "Gestionnaire de paie",
        "Contrôleur de gestion",
        "Comptable",
        "Caissier",
        "Juriste",
        "Assistant(e) de direction",
        "Secrétaire",
        "Administrateur",
        "Informaticien / Responsable IT",
        # Géologie & exploration
        "Géologue",
        "Géologue d'exploration",
        "Géologue de production",
        "Aide-géologue",
        "Technicien géologue",
        "Hydrogéologue",
        "Géotechnicien",
        "Échantillonneur",
        # Topographie
        "Topographe",
        "Aide-topographe",
        "Géomètre",
        # Mine — opérations
        "Surintendant de mine",
        "Chef de mine",
        "Ingénieur minier",
        "Ingénieur d'exploitation",
        "Surintendant de production",
        "Superviseur de production",
        "Chef de quart",
        "Contremaître",
        "Chef d'équipe",
        "Opérateur de foreuse",
        "Opérateur d'excavatrice / pelle",
        "Opérateur de chargeuse",
        "Opérateur de bulldozer",
        "Opérateur de niveleuse",
        "Opérateur de dumper",
        "Opérateur de tombereau",
        "Conducteur d'engins",
        "Chauffeur poids lourd",
        "Manœuvre",
        # Forage & minage
        "Foreur",
        "Aide-foreur",
        "Chef foreur",
        "Boutefeu / Artificier",
        "Aide-mineur",
        "Magasinier explosifs",
        # Traitement / usine
        "Responsable traitement / usine",
        "Métallurgiste",
        "Ingénieur procédé",
        "Opérateur de concasseur",
        "Opérateur de broyeur",
        "Opérateur de laverie",
        "Opérateur CIL / CIP",
        "Opérateur de flottation",
        "Responsable fonderie",
        "Fondeur",
        # Laboratoire
        "Responsable laboratoire",
        "Technicien de laboratoire",
        "Laborantin",
        # Maintenance & atelier
        "Responsable maintenance",
        "Chef mécanicien",
        "Mécanicien chef d'équipe",
        "Mécanicien",
        "Mécanicien engins lourds",
        "Mécanicien diesel",
        "Électricien",
        "Électricien haute tension",
        "Électromécanicien",
        "Mécanicien électricité",
        "Soudeur",
        "Chaudronnier",
        "Hydraulicien",
        "Pneumaticien / Vulcanisateur",
        "Graisseur",
        "Tourneur",
        "Technicien instrumentation",
        "Technicien groupe électrogène",
        # HSE / SST & environnement
        "Responsable HSE / SST",
        "Superviseur HSE",
        "Agent HSE",
        "Secouriste",
        "Infirmier",
        "Médecin du travail",
        "Responsable environnement",
        "Technicien environnement",
        # Logistique & approvisionnement
        "Responsable logistique",
        "Responsable approvisionnement",
        "Acheteur",
        "Gestionnaire de stock",
        "Magasinier",
        "Agent de pesée / bascule",
        "Pompiste",
        "Chauffeur",
        # Sécurité
        "Chef de la sécurité",
        "Agent de sécurité",
        "Gardien",
        # Support & vie de base
        "Cuisinier",
        "Aide-cuisinier",
        "Agent d'entretien",
        "Planton",
        "Stagiaire",
    ]

    entreprise = models.ForeignKey(Entreprise, on_delete=models.CASCADE, related_name="employes")
    nom = models.CharField("nom complet", max_length=160)
    matricule = models.CharField(max_length=40, blank=True, default="")
    poste = models.CharField("intitulé de poste", max_length=120, blank=True, default="")
    equipe = models.CharField("équipe", max_length=60, blank=True, default="")
    rotation = models.CharField("rotation", max_length=60, blank=True, default="")
    sous_traitant = models.BooleanField("sous-traitant", default=False)
    # Biométrie pour le pointage (gabarit d'empreinte, jamais l'image).
    # Donnée personnelle sensible : stockée chiffrée, saisie via le lecteur.
    empreinte_template = models.TextField("gabarit d'empreinte (chiffré)", blank=True, default="")
    empreinte_doigt = models.CharField("doigt enrôlé", max_length=30, blank=True, default="")
    empreinte_enrolee = models.BooleanField("empreinte enrôlée", default=False)
    actif = models.BooleanField(default=True)
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "employé"
        verbose_name_plural = "employés"
        ordering = ["nom"]

    def __str__(self):
        return self.nom


class Pointage(models.Model):
    """Pointage quotidien d'un employé."""

    STATUTS = [
        ("present", "Présent"),
        ("absent", "Absent"),
        ("conge", "Congé"),
        ("repos", "Repos"),
        ("maladie", "Maladie"),
    ]
    POSTES = [("", "—"), ("jour", "Jour"), ("nuit", "Nuit")]

    entreprise = models.ForeignKey(Entreprise, on_delete=models.CASCADE, related_name="pointages")
    employe = models.ForeignKey(Employe, on_delete=models.CASCADE, related_name="pointages")
    date = models.DateField()
    statut = models.CharField(max_length=10, choices=STATUTS, default="present")
    poste = models.CharField(max_length=5, choices=POSTES, blank=True, default="")
    heures = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    note = models.CharField(max_length=200, blank=True, default="")

    class Meta:
        verbose_name = "pointage"
        verbose_name_plural = "pointages"
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(fields=["employe", "date"], name="pointage_unique_employe_date"),
        ]

    def __str__(self):
        return f"{self.employe} — {self.date} ({self.statut})"


class RapportCommentaire(models.Model):
    """Commentaire libre, éditable, attaché au rapport consolidé d'une
    entreprise pour une période donnée (explication des écarts de production)."""

    entreprise = models.ForeignKey(Entreprise, on_delete=models.CASCADE, related_name="rapport_commentaires")
    start = models.DateField()
    end = models.DateField()
    texte = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "commentaire de rapport"
        verbose_name_plural = "commentaires de rapport"
        constraints = [
            models.UniqueConstraint(fields=["entreprise", "start", "end"], name="rapportcommentaire_unique_periode"),
        ]

    def __str__(self):
        return f"Commentaire {self.entreprise} {self.start}→{self.end}"


# ---------------------------------------------------------------------------
# Facturation des clients (comptabilité GOOD ENGINEERS) — « par module souscrit »
# ---------------------------------------------------------------------------
class ModuleTarif(models.Model):
    """Tarif mensuel d'un module. La facture d'une entreprise additionne les
    tarifs de ses modules actifs. Pour le Prestart, on ajoute les quantités
    souscrites (engins, téléphones, sites) multipliées par leur prix unitaire."""

    MODULES = [("forage", "Forage"), ("mine", "Mine"), ("prestart", "Prestart")]

    code = models.CharField("module", max_length=20, unique=True, choices=MODULES)
    libelle = models.CharField("libellé", max_length=80)
    prix_mensuel = models.DecimalField("prix mensuel", max_digits=14, decimal_places=0, default=0)
    # Prix unitaires par mois (Prestart).
    prix_par_engin = models.DecimalField("prix par engin", max_digits=14, decimal_places=0, default=0)
    prix_par_telephone = models.DecimalField("prix par téléphone", max_digits=14, decimal_places=0, default=0)
    prix_par_site = models.DecimalField("prix par site", max_digits=14, decimal_places=0, default=0)
    devise = models.CharField("devise", max_length=8, default="XOF")
    actif = models.BooleanField("actif", default=True)

    class Meta:
        verbose_name = "tarif de module"
        verbose_name_plural = "tarifs de modules"
        ordering = ["code"]

    def __str__(self):
        return f"{self.libelle} — {self.prix_mensuel} {self.devise}/mois"


class Facture(models.Model):
    STATUTS = [
        ("brouillon", "Brouillon"),
        ("emise", "Émise"),
        ("partielle", "Partiellement payée"),
        ("payee", "Payée"),
        ("impayee", "Impayée"),
    ]

    entreprise = models.ForeignKey(Entreprise, on_delete=models.CASCADE, related_name="factures")
    numero = models.CharField("numéro", max_length=30, unique=True)
    periode = models.CharField("période (YYYY-MM)", max_length=7)
    date_emission = models.DateField("date d'émission")
    echeance = models.DateField("échéance", null=True, blank=True)
    devise = models.CharField("devise", max_length=8, default="XOF")
    statut = models.CharField("statut", max_length=12, choices=STATUTS, default="emise")
    note = models.TextField("note", blank=True, default="")
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "facture"
        verbose_name_plural = "factures"
        ordering = ["-periode", "-cree_le"]

    def __str__(self):
        return f"{self.numero} — {self.entreprise}"

    def total(self):
        from decimal import Decimal
        return sum((l.montant for l in self.lignes.all()), Decimal("0"))

    def paye(self):
        from decimal import Decimal
        return sum((p.montant for p in self.paiements.all()), Decimal("0"))

    def reste(self):
        return self.total() - self.paye()

    def maj_statut(self):
        """Recalcule le statut depuis les montants (hors 'brouillon')."""
        if self.statut == "brouillon":
            return
        t, p = self.total(), self.paye()
        if p <= 0:
            self.statut = "impayee"
        elif p >= t:
            self.statut = "payee"
        else:
            self.statut = "partielle"
        self.save(update_fields=["statut"])


class FactureLigne(models.Model):
    facture = models.ForeignKey(Facture, on_delete=models.CASCADE, related_name="lignes")
    libelle = models.CharField("libellé", max_length=120)
    module_code = models.CharField("module", max_length=20, blank=True, default="")
    montant = models.DecimalField("montant", max_digits=14, decimal_places=0, default=0)

    def __str__(self):
        return f"{self.libelle} — {self.montant}"


class Paiement(models.Model):
    MOYENS = [
        ("especes", "Espèces"),
        ("virement", "Virement"),
        ("mobile", "Mobile money"),
        ("cheque", "Chèque"),
        ("autre", "Autre"),
    ]

    facture = models.ForeignKey(Facture, on_delete=models.CASCADE, related_name="paiements")
    date = models.DateField("date")
    montant = models.DecimalField("montant", max_digits=14, decimal_places=0, default=0)
    moyen = models.CharField("moyen", max_length=12, choices=MOYENS, default="virement")
    reference = models.CharField("référence", max_length=80, blank=True, default="")
    note = models.CharField("note", max_length=200, blank=True, default="")
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "paiement"
        verbose_name_plural = "paiements"
        ordering = ["-date", "-cree_le"]

    def __str__(self):
        return f"{self.montant} — {self.facture.numero}"


class PartagePoste(models.Model):
    """Le foreur partage l'avancement de ses postes avec une mine cliente.

    Sert quand la mine et le foreur sont DEUX entreprises différentes (ex. Orezone
    et WAUD). Le foreur crée un code ; la mine le saisit ; à partir de là, la vue
    du poste de la mine affiche le forage de ce foreur. Chacun peut y mettre fin.
    Quand c'est la même entreprise (modules Forage + Mine), aucun partage n'est utile.
    """

    foreur = models.ForeignKey(Entreprise, on_delete=models.CASCADE, related_name="partages_donnes")
    mine = models.ForeignKey(Entreprise, on_delete=models.CASCADE, null=True, blank=True,
                             related_name="partages_recus")
    code = models.CharField("code de partage", max_length=20, unique=True)
    actif = models.BooleanField("actif", default=True)
    cree_le = models.DateTimeField("créé le", auto_now_add=True)
    accepte_le = models.DateTimeField("accepté le", null=True, blank=True)

    class Meta:
        verbose_name = "partage d'avancement du poste"
        verbose_name_plural = "partages d'avancement du poste"
        ordering = ["-cree_le"]

    def __str__(self):
        return f"{self.foreur} → {self.mine or '(en attente)'}"
