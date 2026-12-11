"""Authentification par Keycloak et droits d'édition des réserves.

Le frontend obtient ses jetons du realm du SI de RNF (client public
`socle-spa`, Authorization Code + PKCE) et les présente en
`Authorization: Bearer`. Ce module, adapté de celui d'Ancrage, valide le
jeton localement, par JWKS mis en cache : aucun appel à Keycloak sur le chemin
ordinaire des requêtes.

Comme dans Ancrage, l'auteur d'une modification est un `id_role` local
(`t_roles`) : `user_update` de `t_infos_base_site` et de
`suivi_infos_base_site` y fait référence. L'utilisateur est retrouvé par son
`uuid_role`, le `sub` Keycloak. À sa première requête, il est rattaché à la
ligne qui porte son id_role UsersHub — l'attribut Keycloak `legacy_id_role`,
lu dans le jeton si un mapper l'y place, sinon par l'Admin API. Les lignes
reprises des anciennes modifications attendent ainsi leur titulaire. Un
compte créé directement dans Keycloak n'a pas cet attribut : il reçoit un
id_role de `t_roles_id_role_seq`, qui part de 1 000 000.

Les droits viennent des groupes Keycloak, émis dans le claim `groups` par un
mapper « Group Membership » (chemin complet) du client :

- `/reserves/<code>`, et ses sous-groupes comme `/reserves/<code>/referent` :
  droit d'édition sur la réserve dont `site.code` vaut `<code>`. Ces groupes
  sont entretenus par la plateforme d'inscription et remplacent la liste que
  donnait l'export GeoNature `/exports/api/3` ;
- le groupe d'administration (`KEYCLOAK_GROUPE_ADMIN`) : droit sur toutes les
  réserves, à la place de l'ancien `id_droit_max == 6`.

L'accès à l'application elle-même est filtré par Keycloak, comme pour
GeoNature et Ancrage : le « Client Access Guard » du browser flow exige le
rôle client `access` de `socle-spa`. Un jeton émis pour ce client vaut donc
authentification ; seul le droit sur une réserve reste à vérifier ici.

La configuration manquante ferme les routes (503) au lieu de les ouvrir, et il
n'existe volontairement aucun indicateur pour désactiver la vérification.
"""

import time
from datetime import datetime
from functools import wraps

import jwt
import requests
from flask import current_app, g, jsonify, request
from jwt import PyJWKClient
from sqlalchemy.exc import IntegrityError

from app import db
from models import Role

#: Clients JWKS mémorisés par URL : PyJWKClient garde les clés en cache, le
#: recréer à chaque requête annulerait ce cache.
_jwks_clients = {}

#: Jeton du compte de service de l'Admin API, réutilisé jusqu'à son échéance.
_jeton_admin = {"valeur": None, "echeance": 0}


class ConfigurationManquante(Exception):
    """Le `config.py` ne décrit pas le realm à interroger."""


class AccesRefuse(Exception):
    """Jeton valide, mais dont le titulaire ne peut pas être enregistré dans t_roles."""


def _reglages():
    config = current_app.config
    base_url = (config.get("KEYCLOAK_BASE_URL") or "").rstrip("/")
    realm = config.get("KEYCLOAK_REALM") or ""
    client_id = config.get("KEYCLOAK_APP_CLIENT_ID") or ""
    groupe_admin = (config.get("KEYCLOAK_GROUPE_ADMIN") or "").strip("/")
    if not base_url or not realm or not client_id or not groupe_admin:
        raise ConfigurationManquante(
            "KEYCLOAK_BASE_URL, KEYCLOAK_REALM, KEYCLOAK_APP_CLIENT_ID et "
            "KEYCLOAK_GROUPE_ADMIN doivent être renseignés dans config.py"
        )
    return {
        "base_url": base_url,
        "realm": realm,
        "issuer": f"{base_url}/realms/{realm}",
        "jwks_url": f"{base_url}/realms/{realm}/protocol/openid-connect/certs",
        "client_id": client_id,
        "groupe_admin": groupe_admin,
        # Tolérance d'écart d'horloge entre Keycloak et ce serveur.
        "leeway": config.get("KEYCLOAK_LEEWAY", 60),
        "timeout": config.get("KEYCLOAK_HTTP_TIMEOUT", 10),
    }


def _client_jwks(jwks_url, timeout):
    client = _jwks_clients.get(jwks_url)
    if client is None:
        client = PyJWKClient(jwks_url, cache_keys=True, timeout=timeout)
        _jwks_clients[jwks_url] = client
    return client


def _jeton_de_la_requete():
    morceaux = request.headers.get("Authorization", "").split(None, 1)
    if len(morceaux) != 2 or morceaux[0].lower() != "bearer":
        return None
    return morceaux[1].strip() or None


def verifier_jeton(token):
    """Renvoie les revendications du jeton, ou lève `jwt.InvalidTokenError`.

    L'audience n'est pas confiée à PyJWT : Keycloak place souvent `account`
    dans `aud` et omet le client demandeur. On accepte donc un jeton dont `aud`
    contient notre client, ou à défaut dont `azp` l'est — c'est ce qui
    distingue un jeton émis pour SOCLE d'un jeton du realm obtenu par une
    autre application.
    """
    reglages = _reglages()
    cle = _client_jwks(reglages["jwks_url"], reglages["timeout"]).get_signing_key_from_jwt(token)
    claims = jwt.decode(
        token,
        cle.key,
        algorithms=["RS256", "RS512", "ES256", "ES512"],
        issuer=reglages["issuer"],
        leeway=reglages["leeway"],
        options={"verify_aud": False, "require": ["exp", "iat", "iss", "sub"]},
    )
    audience = claims.get("aud") or []
    if isinstance(audience, str):
        audience = [audience]
    if reglages["client_id"] not in audience and claims.get("azp") != reglages["client_id"]:
        raise jwt.InvalidAudienceError(f"jeton émis pour un autre client que {reglages['client_id']}")
    return claims


def _groupes(claims):
    """Chemins des groupes du jeton, sans `/` initial.

    Selon le réglage « Full group path » du mapper, Keycloak les émet avec ou
    sans `/` en tête : on compare donc des chemins normalisés.
    """
    brut = claims.get("groups")
    if brut is None:
        # Sans mapper, le jeton ne dit rien des groupes : personne n'a de
        # droit. On le signale, sinon le symptôme est un 403 inexplicable —
        # une fois par requête, alors que les groupes y sont lus plusieurs fois.
        if g.get("groupes_signales"):
            return set()
        g.groupes_signales = True
        current_app.logger.warning(
            "Jeton de %s sans claim « groups » : le mapper Group Membership de %s est-il configuré ?",
            claims.get("preferred_username") or claims.get("sub"),
            current_app.config.get("KEYCLOAK_APP_CLIENT_ID"),
        )
        return set()
    return {gr.strip().strip("/") for gr in brut if isinstance(gr, str) and gr.strip("/ ")}


def est_admin(claims):
    """Membre du groupe d'administration de SOCLE : droit sur toutes les réserves."""
    return _reglages()["groupe_admin"] in _groupes(claims)


def codes_reserves(claims):
    """Codes des réserves dont l'utilisateur est membre (`/reserves/<code>[/…]`)."""
    codes = set()
    for chemin in _groupes(claims):
        morceaux = chemin.split("/")
        if len(morceaux) >= 2 and morceaux[0] == "reserves" and morceaux[1]:
            codes.add(morceaux[1])
    return codes


def peut_editer(claims, code):
    """L'utilisateur peut-il modifier la fiche de la réserve `code` ?"""
    if not code:
        return False
    return est_admin(claims) or code in codes_reserves(claims)


def _jeton_admin_api(reglages):
    config = current_app.config
    client_id = config.get("KEYCLOAK_ADMIN_CLIENT_ID")
    secret = config.get("KEYCLOAK_ADMIN_CLIENT_SECRET")
    if not client_id or not secret:
        raise ConfigurationManquante(
            "jeton sans legacy_id_role, et KEYCLOAK_ADMIN_CLIENT_ID / _SECRET absents pour le lire"
        )
    if _jeton_admin["valeur"] and time.time() < _jeton_admin["echeance"]:
        return _jeton_admin["valeur"]
    reponse = requests.post(
        f"{reglages['issuer']}/protocol/openid-connect/token",
        data={"grant_type": "client_credentials", "client_id": client_id, "client_secret": secret},
        timeout=reglages["timeout"],
    )
    reponse.raise_for_status()
    donnees = reponse.json()
    # Marge de 30 s : un jeton qui expire pendant l'appel serait refusé.
    _jeton_admin.update(valeur=donnees["access_token"],
                        echeance=time.time() + int(donnees.get("expires_in", 60)) - 30)
    return _jeton_admin["valeur"]


def attributs_keycloak(sub):
    """Attributs du compte Keycloak (`legacy_id_role`…), par l'Admin API."""
    reglages = _reglages()
    reponse = requests.get(
        f"{reglages['base_url']}/admin/realms/{reglages['realm']}/users/{sub}",
        headers={"Authorization": f"Bearer {_jeton_admin_api(reglages)}"},
        timeout=reglages["timeout"],
    )
    reponse.raise_for_status()
    return reponse.json().get("attributes") or {}


def _premiere_valeur(brut):
    """Un attribut Keycloak, ou un mapper multivalué, donne une liste."""
    if isinstance(brut, list):
        brut = brut[0] if brut else None
    return None if brut in (None, "") else brut


def id_role_usershub(claims):
    """id_role UsersHub du compte, ou None pour un compte né dans Keycloak.

    Lu dans le jeton s'il le porte, sinon dans les attributs du compte par
    l'Admin API. Si celle-ci est injoignable, l'exception remonte : mieux vaut
    refuser une première connexion que créer une seconde identité à un
    utilisateur qui en a déjà une.
    """
    brut = _premiere_valeur(claims.get("legacy_id_role"))
    if brut is None:
        brut = _premiere_valeur(attributs_keycloak(claims["sub"]).get("legacy_id_role"))
    if brut is None:
        return None
    try:
        return int(brut)
    except (TypeError, ValueError):
        current_app.logger.warning("legacy_id_role inexploitable (%r) pour %s, ignoré", brut, claims["sub"])
        return None


def _role_pour_nouveau_compte(claims, maintenant):
    """Ligne `t_roles` à créer — ou à rattacher — pour un `sub` encore inconnu."""
    sub = claims["sub"]
    id_role = id_role_usershub(claims)
    existant = db.session.get(Role, id_role) if id_role is not None else None
    if existant is not None:
        # Rôle déjà cité dans une modification, ou compte Keycloak recréé :
        # l'attribut vient de la plateforme d'inscription, l'utilisateur ne
        # peut pas le modifier.
        current_app.logger.info(
            "id_role %s rattaché au compte Keycloak %s (uuid précédent : %s)",
            existant.id_role, sub, existant.uuid_role,
        )
        existant.uuid_role = sub
        return existant
    # Sans id_role hérité, la valeur par défaut de la colonne puise dans
    # t_roles_id_role_seq.
    role = Role(id_role=id_role, uuid_role=sub, date_insert=maintenant)
    db.session.add(role)
    return role


def provisionner(claims, rafraichir=False):
    """Recopie l'utilisateur du jeton dans `t_roles` et renvoie sa ligne.

    Sans `rafraichir`, une ligne existante est rendue telle quelle : c'est le
    cas de toutes les requêtes ordinaires. `/me`, appelé à chaque ouverture de
    session, rafraîchit nom et adresse.
    """
    role = Role.query.filter_by(uuid_role=claims["sub"]).first()
    if role is not None and not rafraichir:
        return role

    maintenant = datetime.now()
    if role is None:
        role = _role_pour_nouveau_compte(claims, maintenant)
    role.identifiant = claims.get("preferred_username")
    role.prenom_role = claims.get("given_name")
    role.nom_role = claims.get("family_name")
    role.email = claims.get("email")
    role.date_update = maintenant
    try:
        db.session.commit()
    except IntegrityError as erreur:
        db.session.rollback()
        # Deux premières requêtes simultanées du même compte : la seconde
        # trouvera la ligne créée par la première à la prochaine requête.
        raise AccesRefuse(f"utilisateur {claims['sub']} non enregistrable : {erreur.orig}")
    return role


def refus_edition(code):
    """Réponse 403 à renvoyer quand l'utilisateur n'a pas de droit sur la réserve."""
    current_app.logger.info(
        "Modification de la réserve %s refusée à %s",
        code, g.claims.get("preferred_username") or g.claims.get("sub"),
    )
    return jsonify(type="bug", msg="Vous n'avez pas de droit de modification sur cette réserve"), 403


def _authentifier(rafraichir):
    """Valide la requête ; renvoie None, ou la réponse d'erreur à rendre."""
    token = _jeton_de_la_requete()
    if not token:
        return jsonify({"error": "authentification requise"}), 401
    try:
        g.claims = verifier_jeton(token)
        g.utilisateur = provisionner(g.claims, rafraichir)
    except ConfigurationManquante as erreur:
        current_app.logger.error("Keycloak mal configuré : %s", erreur)
        return jsonify({"error": "service indisponible"}), 503
    except jwt.PyJWTError as erreur:
        # La cause est journalisée, pas renvoyée : le client n'a pas à savoir
        # lequel des contrôles a échoué.
        current_app.logger.info("Jeton refusé : %s", erreur)
        return jsonify({"error": "jeton invalide"}), 401
    except AccesRefuse as erreur:
        current_app.logger.warning("Utilisateur non rattachable : %s", erreur)
        return jsonify({"error": "compte non rattaché à SOCLE"}), 403
    except Exception as erreur:  # réseau JWKS ou Admin API, clé introuvable…
        db.session.rollback()
        current_app.logger.error("Authentification impossible : %s", erreur)
        return jsonify({"error": "service indisponible"}), 503
    return None


def auth_requise(view):
    """Exige un utilisateur authentifié ; l'expose en `g.utilisateur` (et `g.claims`)."""

    @wraps(view)
    def wrapper(*args, **kwargs):
        erreur = _authentifier(rafraichir=False)
        return erreur or view(*args, **kwargs)

    return wrapper


def auth_requise_avec_rafraichissement(view):
    """Comme `auth_requise`, en remettant à jour nom et adresse depuis le jeton."""

    @wraps(view)
    def wrapper(*args, **kwargs):
        erreur = _authentifier(rafraichir=True)
        return erreur or view(*args, **kwargs)

    return wrapper
