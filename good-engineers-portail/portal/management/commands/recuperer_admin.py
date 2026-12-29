"""Récupération de l'accès super-administrateur du portail.

Seulement sur demande : dans Coolify, définir RESET_PORTAL_ADMIN ou PORTAL_ADMIN_PASSWORD
avec le NOUVEAU mot de passe, redéployer, se connecter, puis RETIRER la variable
(sinon le mot de passe est remis à cette valeur à chaque démarrage).

Sans variable, rien n'est modifié. Il n'y a aucun mot de passe dans le code.
Ne touche qu'au compte « proprietaire » (ou PORTAL_ADMIN_USERNAME).
"""
import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

RECOVERY_USERNAME = "proprietaire"
_FLAG_VALUES = {"1", "true", "on", "yes", "off", "0", "false", "no"}
MIN_LENGTH = 10


class Command(BaseCommand):
    help = "Crée ou réinitialise, sur demande, le super-administrateur du portail."

    def handle(self, *args, **options):
        User = get_user_model()
        username = (os.environ.get("PORTAL_ADMIN_USERNAME") or RECOVERY_USERNAME).strip() or RECOVERY_USERNAME
        flag = (os.environ.get("RESET_PORTAL_ADMIN") or "").strip()
        password = flag if flag.lower() not in _FLAG_VALUES else ""
        password = password or (os.environ.get("PORTAL_ADMIN_PASSWORD") or "").strip()

        if not password:
            if flag.lower() in {"1", "true", "on", "yes"}:
                self.stdout.write("⚠️ RESET_PORTAL_ADMIN sans mot de passe : rien n'est modifié. Mettez le nouveau mot de passe comme valeur.")
            elif not User.objects.filter(is_superuser=True, is_active=True).exists():
                self.stdout.write("⚠️ Aucun administrateur : définissez PORTAL_ADMIN_PASSWORD puis redéployez pour créer le compte.")
            return
        if len(password) < MIN_LENGTH:
            self.stdout.write(f"⚠️ Mot de passe trop court ({MIN_LENGTH} caractères minimum) : rien n'est modifié.")
            return
        user = User.objects.filter(username__iexact=username).first()
        action = "réinitialisé" if user else "créé"
        user = user or User(username=username)
        user.is_staff = user.is_superuser = user.is_active = True
        user.set_password(password)
        user.save()
        self.stdout.write(f"🔑 Admin portail « {username} » {action}. Connectez-vous puis RETIREZ RESET_PORTAL_ADMIN / PORTAL_ADMIN_PASSWORD.")
