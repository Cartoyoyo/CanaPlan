# -*- coding: utf-8 -*-
"""Apres un envoi accepte, retire de plugins.qgis.org les versions plus anciennes
(tags vX.Y.Z du depot) que la moderation n'a pas validees. Une version validee
n'est jamais touchee. Un echec est signale sans remettre en cause l'envoi.

    python .github/nettoyer_anciennes_versions.py             # nettoie
    python .github/nettoyer_anciennes_versions.py --dry-run   # liste seulement

Identifiants : variables d'environnement OSGEO_USERNAME / OSGEO_PASSWORD.
Range sous .github/ : ce fichier n'entre pas dans le ZIP du plugin.
"""

import http.cookiejar
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import quote

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = "CanaPlan"
SITE = "https://plugins.qgis.org"
USER_AGENT = "CanaPlan-publish/1.0 (+https://github.com/Cartoyoyo/CanaPlan)"
TAG = re.compile(r"^v(\d+(?:\.\d+)+)$")
CSRF = re.compile(r'name="csrfmiddlewaretoken"\s+value="([^"]+)"')


def read_version():
    path = os.path.join(PLUGIN_DIR, "metadata.txt")
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if line.startswith("version="):
                return line.split("=", 1)[1].strip()
    raise SystemExit("Version absente de metadata.txt")


def version_key(text):
    return tuple(int(part) for part in text.split("."))


def _scrub(text, secret):
    """Efface le secret (brut et encode) d'un message avant de l'afficher."""
    for value in (secret, quote(secret or "", safe="")):
        if value and value in text:
            text = text.replace(value, "***")
    return text


# ----------------------------------------------------------------------
# Nettoyage des versions non validees
# ----------------------------------------------------------------------

def tagged_versions():
    """Versions publiees par un tag vX.Y.Z du depot, lues dans .git (refs/tags et
    packed-refs) : le workflow recupere tous les tags (fetch-depth: 0)."""
    git = os.path.join(PLUGIN_DIR, ".git")
    names = set()
    tags_dir = os.path.join(git, "refs", "tags")
    if os.path.isdir(tags_dir):
        names.update(os.listdir(tags_dir))
    packed = os.path.join(git, "packed-refs")
    if os.path.exists(packed):
        with open(packed, encoding="utf-8") as handle:
            for line in handle:
                ref = line.strip().split(" ")[-1]
                if ref.startswith("refs/tags/"):
                    names.add(ref[len("refs/tags/"):])
    return [m.group(1) for m in (TAG.match(name) for name in names) if m]


class Site:
    """Session sur plugins.qgis.org (cookies, jeton CSRF de Django)."""

    def __init__(self):
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def _open(self, path, fields=None, referer=None):
        headers = {"User-Agent": USER_AGENT}
        data = None
        if fields is not None:
            data = urllib.parse.urlencode(fields).encode("utf-8")
            headers["Referer"] = SITE + (referer or path)    # exige par Django en HTTPS
        request = urllib.request.Request(SITE + path, data=data, headers=headers)
        with self.opener.open(request, timeout=60) as response:     # adresse https fixe (SITE)
            return response.geturl(), response.read().decode("utf-8", "replace")

    def get(self, path):
        """(url finale, html), ou (None, None) si la page n'existe pas (404)."""
        try:
            return self._open(path)
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None, None
            raise

    def post(self, path, fields, referer=None):
        return self._open(path, fields, referer)

    def approval(self, version):
        """'yes', 'no', ou None si la version n'est pas (ou plus) sur le site."""
        _, html = self.get("/plugins/{0}/version/{1}/".format(PACKAGE, version))
        if html is None:
            return None
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
        match = re.search(r"\bApproved (yes|no)\b", text)
        return match.group(1) if match else "?"

    def login(self, user, password):
        _, html = self.get("/accounts/login/")
        token = CSRF.search(html or "")
        if not token:
            raise RuntimeError("formulaire de connexion introuvable")
        url, html = self.post("/accounts/login/", {
            "csrfmiddlewaretoken": token.group(1), "login": user, "password": password})
        if urllib.parse.urlparse(url).path.startswith("/accounts/login") or 'name="password"' in html:
            raise RuntimeError("connexion refusee")

    def delete(self, version):
        path = "/plugins/{0}/version/{1}/delete/".format(PACKAGE, version)
        _, html = self.get(path)
        token = CSRF.search(html or "")
        if not token:
            raise RuntimeError("page de confirmation introuvable")
        self.post(path, {"csrfmiddlewaretoken": token.group(1), "delete_confirm": "1"}, referer=path)


def clean_unapproved(current, user, password, dry_run=False):
    """Supprime les versions taguees plus anciennes que `current` et non validees."""
    site = Site()
    older = sorted((v for v in tagged_versions() if version_key(v) < version_key(current)), key=version_key)
    targets = []
    for version in older:
        state = site.approval(version)
        label = {"yes": "validee, conservee", "no": "non validee", None: "absente du site", "?": "etat illisible"}
        print("  {0} : {1}".format(version, label.get(state, state)))
        if state == "no":
            targets.append(version)
    if not targets:
        print("Aucune ancienne version a retirer.")
        return 0
    if dry_run:
        print("Essai a blanc : seraient supprimees {0}.".format(", ".join(targets)))
        return 0
    try:
        site.login(user, password)
    except (RuntimeError, urllib.error.URLError, OSError) as error:
        print("ATTENTION : nettoyage impossible ({0}). A supprimer a la main : {1}".format(
            _scrub(str(error), password),
            ", ".join("{0}/plugins/{1}/version/{2}/".format(SITE, PACKAGE, v) for v in targets)))
        return 1
    failed = []
    for version in targets:
        try:
            site.delete(version)
        except (RuntimeError, urllib.error.URLError, OSError) as error:
            print("  {0} : echec de la suppression ({1})".format(version, _scrub(str(error), password)))
            failed.append(version)
            continue
        if site.approval(version) is None:
            print("  {0} : supprimee".format(version))
        else:
            print("  {0} : toujours presente apres la suppression".format(version))
            failed.append(version)
    if failed:
        print("ATTENTION : a supprimer a la main : {0}".format(
            ", ".join("{0}/plugins/{1}/version/{2}/".format(SITE, PACKAGE, v) for v in failed)))
        return 1
    return 0


def main():
    version = read_version()
    print("Versions anterieures a {0} :".format(version))
    if "--dry-run" in sys.argv:
        return clean_unapproved(version, None, None, dry_run=True)
    user = os.environ.get("OSGEO_USERNAME")
    password = os.environ.get("OSGEO_PASSWORD")
    if not user or not password:
        print("ATTENTION : identifiants absents, rien n'est supprime.")
        return 1
    return clean_unapproved(version, user, password)


if __name__ == "__main__":
    sys.exit(main())
