# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Projet

SOCLE V2 : saisie et consultation des données de géodiversité des réserves naturelles françaises (RNF). Stack GeoNature : Flask 3 + Angular 22 + PostgreSQL/PostGIS. Interface, modèles et commentaires sont en français — garder cette langue pour les libellés, messages d'erreur utilisateur et noms de champs métier.

## Mise en route (obligatoire avant tout développement)

Trois éléments ne sont pas versionnés et doivent exister :

1. **Node 22.22 minimum** — Angular 22 refuse de démarrer en deçà. Un `.nvmrc` fixe la version :
   ```bash
   cd frontend && nvm use
   ```
2. **`backend/config.py`** — copier `backend/config_sample.py` et renseigner la base, UsersHub et le mail.
3. **`frontend/src/environments/environment.ts` et `environment.prod.ts`** — gitignorés, absents du dépôt, mais importés par les services. Deux clés seulement y sont lues :
   - `apiUrl` — backend SOCLE, à aligner sur `API_ENDPOINT` (par défaut `http://127.0.0.1:5068`). **L'intercepteur n'ajoute le jeton Keycloak qu'aux requêtes qui commencent par cette adresse** : un `apiUrl` qui ne correspond pas à l'URL réellement appelée fait répondre 401 à toutes les routes protégées ;
   - `turnstileSiteKey` — clé publique Cloudflare Turnstile du formulaire de contact.

   Les anciennes clés `apiGeoNature`, `token`, `id_application`, `apiPnUH` et `flask_server` ne servent plus depuis le passage à Keycloak.

Le schéma métier est décrit par les migrations Alembic de `backend/migrations`, désormais versionnées. Une installation neuve se monte ainsi :

```bash
createdb socle -T template0 && psql socle -c 'create extension postgis' -c 'create schema infoterre'
cd backend && FLASK_APP=wsgi.py venv/bin/python -m flask db upgrade
```

Deux points à connaître avant de toucher aux migrations :

- `env.py` filtre les tables via `include_object` : Alembic ne gère que celles déclarées dans `models.py`. Sans ce filtre, un autogenerate propose de supprimer les tables de pypnusershub, celles de PostGIS et le schéma `infoterre`, qu'aucun modèle ne décrit.
- l'autogénération **n'importe pas `geoalchemy2`** alors qu'elle émet `geoalchemy2.types.Geometry`, et **redéclare les index spatiaux** `idx_<table>_<colonne>` que geoalchemy2 crée lui-même avec la table. Les deux font échouer la migration ; les corriger à la main après chaque `flask db migrate`.

Les données, elles, ne sont pas dans le dépôt : les migrations créent les tables, pas leur contenu (nomenclatures, INPG, carte BRGM).

Elle contient deux schémas : `public` (données métier) et `infoterre` (carte géologique BRGM — `s_fgeol` fait ~1 M de polygones, `echelle` l'échelle stratigraphique). Attention au nom : `config_sample.py` propose `socle2`, alors que la base de travail s'appelle `socle` — vérifier `SQLALCHEMY_DATABASE_URI` avant de conclure à un problème de droits.

## Commandes

Backend (depuis `backend/`) — Python **3.13 ou 3.14**. `requirements.txt` est figé par `pip freeze` sur une pile moderne (Flask 3, SQLAlchemy 2, pypnusershub 3) ; regénérer le fichier de la même façon après toute montée de version.

```bash
uv venv --python 3.14 venv            # ou pyenv / python3.13 -m venv
venv/bin/python -m pip install -r requirements.txt
python wsgi.dev.py          # dev, debug, port 5068
FLASK_APP=wsgi.py flask run --port 5080   # variante VS Code (.vscode/launch.json)
```

Frontend (depuis `frontend/`) :
```bash
nvm use                     # Node 22, voir .nvmrc
npm start                   # ng serve, http://127.0.0.1:4200
npm run build               # build production dans dist/socle2
npm test                    # Karma + Jasmine, Chrome
ng test --include='**/sites.service.spec.ts'   # un seul fichier de test
```

`psycopg2` (et non `psycopg2-binary`) est compilé depuis les sources : `libpq-dev` et `pg_config` doivent être présents. Un `.claude/launch.json` lance le front.

Il n'y a ni linter ni test backend configuré. Les `.spec.ts` du frontend sont les squelettes générés par le CLI : les tests ne sont pas une pratique établie ici.

## Architecture

### Backend — un module Flask à plat, pas de factory

`app.py` crée `app`, `db`, `ma`, `mail` au niveau module ; `models.py`, `schemas.py` et `routes.py` importent ces objets depuis `app`. Conséquence : les imports sont circulaires par conception et l'ordre dans `app.py` compte (blueprints enregistrés après la création des extensions). Pas de blueprint par domaine : toutes les routes métier vivent dans `routes.py` sous un unique `bp`.

Les routes d'écriture sont protégées par `@auth_requise` (`auth.py`, voir « Authentification et droits ») et vérifient le droit sur la réserve avec `peut_editer(g.claims, site.code)`. **Une route ajoutée sans ce décorateur est ouverte** : rien ne protège le blueprint dans son ensemble, et les routes de lecture restent publiques à dessein. Le blueprint `/auth` de pypnusershub n'est plus monté ; le paquet reste dans `requirements.txt` sans être importé.

Sérialisation : Marshmallow (`schemas.py`) avec `SQLAlchemyAutoSchema`. Les géométries ne sont jamais exposées en WKB : chaque schéma concerné définit une `fields.Method` qui convertit via `geoalchemy2.shape.to_shape` + `shapely.geometry.mapping` pour produire du GeoJSON. Les schémas sont souvent instanciés avec `only=(...)` pour limiter la charge ; les routes de liste y associent `load_only` / `joinedload` (voir `/sites-simple-centroides`) — garder ce couple schéma/requête cohérent lors d'un ajout de champ.

### Modèle de données

`Site` (table `site`) est le pivot. Particularités à connaître :

- **`slug`** est la clé d'accès publique : l'API et le routing Angular adressent les sites par slug (`/site/<slug>`, `/t_infos_base_site/<slug>`), pas par `id_site`.
- **Périmètres de protection** : auto-référence `id_perimetre_protection` + drapeau `perimetre_protection`. Les listes filtrent systématiquement `Site.perimetre_protection != True` pour ne pas afficher un périmètre comme une réserve.
- **Déclassement** : `ancienne_reserve`, `date_declassement`, `raison_declassement`. RADIS ne supprime jamais une réserve sortie du réseau, il la déclasse — SOCLE fait de même. Supprimer le site emporterait sa fiche géologique et ses rattachements INPG, décisions de gestionnaire comprises. Les listes (`/sites-simple-centroides`, `/sites-dans-bbox`, `/sites-pour-admin`) excluent les réserves déclassées comme elles excluent les périmètres de protection ; `/site/<slug>` continue de les servir, et la synthèse affiche un bandeau.
- **`TInfosBaseSite`** (`t_infos_base_site`, PK = FK vers `site.id_site`) porte toutes les réponses du questionnaire géologique. Une entrée vide est créée à l'insertion d'un site par le trigger `trg_cree_infos_base_site`, **sauf pour les périmètres de protection**, qui n'ont pas de questionnaire propre. Sans ce trigger, un site créé par la synchronisation n'avait pas de fiche du tout : 13 réserves étaient dans ce cas. `completion` (float 0–1) y est stocké mais n'est jamais écrit par le code applicatif — il est calculé en base. Idem pour `suivi_infos_base_site` (`SuivisModifs`, colonnes JSONB `ancien`/`nouveau`) : l'historique est alimenté côté base, l'application ne fait que le relire et le mettre en forme (`transform_modifications` dans `routes.py`, avec son dictionnaire de libellés français par champ).
- **INPG** (inventaire national du patrimoine géologique, source externe) : table `inpg` en lecture, liée par `cor_site_inpg` qui porte `active` / `raison_desactive` — un gestionnaire peut invalider un rattachement INPG sans supprimer la donnée (`/invalid-inpg-from-site`, `/revalid-inpg-from-site`). **`cor_site_inpg` est entretenue par un trigger** (`trg_maj_cor_site_inpg` sur `site`) : toute modification du périmètre recalcule les recoupements `ST_Intersects`. Il n'écrase jamais un lien existant, ce qui préserve les décisions des gestionnaires ; il ne supprime que les liens dont l'emprise ne recoupe plus la réserve. Ne pas écrire dans cette table depuis l'application sans tenir compte du trigger.
- **Nomenclatures** : `t_nomenclatures` / `bib_nomenclatures_types` à la mode GeoNature. Les `id_type` sont codés en dur dans les composants Angular (6 = âges, 7 = substances), pas résolus par mnémonique.
- Tables d'association déclaratives (`cor_site_ages`, `cor_site_stratotype`, `cor_site_sfgeol`) avec `ondelete="CASCADE"` et `passive_deletes=True`.

`PUT /t_infos_base_site/<slug>` est la route centrale (~175 lignes) : elle reçoit le payload du questionnaire sous forme d'objets imbriqués (`contains_paleontological_heritage.answer`, `.vertebrates`, …), applique les champs un à un avec la valeur existante en défaut, puis reconstruit les relations (stratotypes, patrimoines, substances). Toute évolution du questionnaire touche conjointement cette route, `models.py`, le composant `questionnaire-simplifie` et son modèle TypeScript.

### Frontend — Angular 22, modules eager, un seul NgModule

`app.module.ts` déclare tout (pas de lazy loading). Les composants du projet portent `standalone: false` explicitement : en Angular 19 le défaut est l'inverse, et sans ce drapeau le NgModule refuse de les déclarer (NG6008). Les composants du sous-module, eux, sont standalone et sont importés dans le NgModule. Toutes les routes sont enfants de `NavHomeComponent`, qui vient du sous-module `home-rnf`.

Deux sources de configuration coexistent :
- `src/environments/*.ts` (gitignoré) — `apiUrl` et `turnstileSiteKey`.
- `src/conf/app.config.ts` (versionné) pour le paramétrage de la coquille `home-rnf` : titres, menu, recherche, `API_ENDPOINT`, et l'adresse, le realm et le client Keycloak. Les deux dupliquent l'endpoint API : les tenir synchronisés.

### `src/app/core` — l'ancien socle `home-rnf`

`core/` contient ce qui venait du sous-module `RNF-SI/home-rnf` : coquille applicative (`nav-home`), pages de connexion, déconnexion, mot de passe oublié, 404 et accès refusé, les guards, `AuthService`, `ExcelService` et `SearchService`.

**Le sous-module a été supprimé, ne pas le remettre.** Ses branches avaient divergé en parallèle depuis plus d'un an — `angular-19` et `keycloak` ne partagent aucun commit — si bien qu'il ne jouait plus son rôle de base commune tout en bloquant les montées de version d'Angular. Seul ce que SOCLE utilise a été repris ; `mail.service`, le formulaire de contact du socle, `loading-spinner`, `input-error` et `redirect.service` ont été abandonnés.

L'authentification est isolée dans `core/auth/` ; elle est passée à Keycloak sur le modèle d'Ancrage (voir plus bas), et non depuis la branche `keycloak` du sous-module, bâtie sur Angular 15.

`src/conf/app.config.ts` reste le paramétrage de cette coquille : titres, menu, recherche, `displayFooter`, `displayPartners`.

### Synchronisation des réserves depuis RADIS

Les périmètres et les métadonnées des réserves viennent de **RADIS** (equipe-app, `RNF-SI/equipe-app`), l'outil de gestion des données réserves. SOCLE les **tire** par l'API publique de RADIS :

```bash
cd backend && FLASK_APP=wsgi.py venv/bin/python -m flask synchro-radis --a-blanc
```

Deux clés dans `config.py` : `RADIS_API_URL` et `RADIS_API_KEY` (header `X-API-Key`, clé à demander au Pôle SI). Sans elles la commande échoue tout de suite.

**Le flux était inversé.** RADIS écrivait directement dans `public.site` par un bind cross-base (`_sync_reserve_to_socle`, dans `backend/routes/reserve.py` de equipe-app) : un UPDATE puis, à zéro ligne touchée, un INSERT en SQL brut, déclenché par quatre évènements et dont les exceptions étaient avalées. Ce flux poussait mais ne réconciliait jamais, d'où les deux symptômes : aucune entrée dans `t_infos_base_site`, et une réserve déclassée dans RADIS qui restait affichée dans SOCLE. **Le push de RADIS reste en place jusqu'à ce que cette commande tourne en production** ; le retirer avant figerait SOCLE.

La commande lit `/reserves/inventaire` (l'état d'ensemble, déclassées incluses) puis `/reserves?ancienne_reserve=all&geometry=full` page par page. Ce que `synchro_radis.py` ne fait **jamais** — chaque point correspond à un dégât constaté ou évité :

- **supprimer un site** : un déclassement se répercute dans `ancienne_reserve` ;
- **écraser un `slug`** : c'est la clé d'accès publique, le recalculer au renommage casserait toutes les URL. Il n'est posé qu'à la création, par `python-slugify` — la même bibliothèque que RADIS, pour produire les mêmes slugs ;
- **effacer une géométrie** : une réserve dont RADIS ignore le périmètre garde celui de SOCLE. Écrire NULL ferait en plus supprimer tous ses liens INPG par `trg_maj_cor_site_inpg` ;
- **toucher un périmètre de protection**, `creation_geol`, ou quoi que ce soit d'inchangé.

**Les périmètres se comparent à neuf décimales**, pas au bit près. `ST_AsGeoJSON` arrondit à neuf décimales : un aller-retour par l'API n'est jamais identique au `double precision` stocké, si bien que `ST_OrderingEquals` — et même `ST_Equals` — répondaient « différent » pour les 390 réserves à chaque passage, réécrivant tous les périmètres et relançant le croisement INPG pour rien. Neuf décimales de degré valent un dixième de millimètre : c'est la finesse que l'API transmet, donc celle à laquelle la question a un sens. Avec cette comparaison la commande est idempotente : le second passage ne modifie rien.

La commande tourne chaque nuit par un minuteur systemd (`backend/deploiement/socle-synchro-radis.{service,timer}`), rejoué après une coupure : elle est idempotente, un second passage ne modifie rien.

Un site de SOCLE dont le `code` est inconnu de RADIS est **signalé, jamais touché** : l'absence peut venir d'un code saisi de travers autant que d'une réserve disparue.

### Formulaire de contact — ticket Zammad

`POST /contact` vérifie le jeton Cloudflare Turnstile puis ouvre un ticket Zammad, sur le modèle de `cicada_vitrine`. Le jeton d'API Zammad et le secret Turnstile ne quittent jamais le serveur : le frontend ne connaît que cette route.

Quatre clés dans `config.py` (documentées dans `config_sample.py`) : `ZAMMAD_URL`, `ZAMMAD_TOKEN`, `ZAMMAD_GROUP`, `TURNSTILE_SECRET`. Si l'une manque, la route répond 500 plutôt que d'envoyer sans vérification — elle **échoue volontairement fermée**.

**Les droits Zammad sont par groupe.** Le jeton doit appartenir à un agent ayant `create` sur le groupe visé ; un jeton d'une autre application RNF liste bien les groupes mais reçoit un 403 « Not authorized » à la création. Le détail du refus est journalisé côté serveur, le client ne voit qu'un message générique : en cas de 502, lire les logs du backend.

**Le nom du groupe est un chemin complet.** Zammad imbrique les groupes avec `::` et l'API attend le nom exact : c'est `Support SI RNF::Support SOCLE`, pas `Support SOCLE`. Un nom partiel fait refuser la création du ticket.

**Zammad n'est pas joignable par son nom public depuis le serveur SOCLE.** Les deux sont des conteneurs derrière pfSense : le nom public résout vers l'extérieur, sans réflexion NAT, et la connexion est refusée. Le TLS est terminé par un conteneur proxy distinct, sur un autre sous-réseau que Zammad. La résolution est corrigée par un *Host Override* sur le DNS Resolver de pfSense, ce qui laisse le nom et le certificat valides et n'impose rien à `config.py`. Pour diagnostiquer : Zammad répond **403** à un appel d'API sans jeton, pas 401 — un 403 n'est donc pas en soi un problème de droits.

Le ticket est créé avec `customer_id: guess:<email>`, qui laisse Zammad créer le demandeur à la volée.

L'article porte `sender: Customer`, qui l'attribue au demandeur et non à l'agent du jeton.

**Ne pas basculer l'article en `type: email` pour préremplir le destinataire d'une réponse.** Essayé : Zammad refuse en 422 `email_recipient — Sending an email without a valid recipient is not possible`, car il valide un destinataire dès que le type est `email`, y compris avec `sender: Customer`. Le faire passer demanderait de renseigner aussi `to` avec l'adresse du support, au risque d'un envoi sortant réel. Les `MAIL_DEST_TECHNIQUE` / `MAIL_DEST_GEOL` ne servent plus : le routage par sujet se fait dans Zammad, pas dans le code.

**Turnstile plutôt que reCAPTCHA** : pas de cookie de pistage, pas de puzzle dans la plupart des cas, conforme au RGPD sans bandeau de consentement. Le widget vit dans `core/components/captcha/`, adapté de celui de `cicada_vitrine`.

**Les clés Turnstile sont liées à des noms d'hôte.** Une clé d'un autre site renvoie l'erreur `110200` (domaine non autorisé) et le widget ne s'affiche pas. En développement, `environment.ts` utilise la paire de test Cloudflare (`1x00000000000000000000AA` côté client, `1x0000000000000000000000000000000AA` côté serveur), qui accepte tout. La production exige un widget Turnstile déclaré pour le domaine de SOCLE.

### Authentification et droits — Keycloak

Repris d'Ancrage (`~/dev/ancrage`, `backend/auth.py` et `frontend/src/app/core/auth/`).

**Frontend** (`core/auth/`) : client public `socle-spa` du realm `si-rnf`, en Authorization Code + PKCE. Les gardes appellent `beginKeycloakLogin()`, qui redirige vers Keycloak ; `AuthCallbackComponent` (`/auth/callback`) vérifie le `state`, échange le code contre les jetons (stockés en `localStorage`) puis appelle **`GET /me`**. `apiTokenInterceptor` ajoute le jeton aux seules requêtes vers `environment.apiUrl` et le rafraîchit au besoin — ne pas poser `Authorization` dans les services, ni vers Keycloak (l'en-tête casse l'échange du code). `/login` et `/logout` ne s'activent jamais : leurs gardes redirigent. Il n'y a plus de boîte de dialogue de connexion ni de page « mot de passe oublié » : tout se passe sur Keycloak.

**Droits** : ils viennent des groupes Keycloak du jeton, émis dans le claim `groups` :
- `/reserves/<code>` (et ses sous-groupes comme `/reserves/<code>/referent`) donne le droit de modifier la réserve dont `site.code` vaut `<code>`. Ces groupes sont entretenus par la plateforme d'inscription (`~/dev/inscription`) ;
- `KEYCLOAK_GROUPE_ADMIN` (`/applications/socle/admin`) donne le droit sur toutes les réserves — c'est l'ancien `id_droit_max === 6`.

**C'est le backend qui interprète les groupes** (`codes_reserves`, `est_admin`, `peut_editer` dans `auth.py`). `/me` renvoie `{identifiant, prenom_role, nom_role, email, admin, reserves}` ; le frontend s'en sert pour l'affichage (`AuthService.peutEditer(code)`, `reserveGuard`) sans refaire la règle. `/me` est rappelé une fois par chargement (`restoreSession()`, déclenché par `nav-home`), pour suivre un changement de groupes.

**Ce que Keycloak doit fournir** :
- le client `socle-spa` : public, standard flow, PKCE S256, URI de retour `<origine>/auth/callback` (production, et en développement `http://localhost:4200` comme `http://127.0.0.1:4200` : l'URI envoyée suit l'origine de l'onglet), post-logout `<origine>/` ;
- **un mapper « Group Membership » avec le chemin complet**, sur le client ou un scope par défaut. Sans lui, le jeton n'a pas de claim `groups`, personne n'a de droit, et `auth.py` journalise un avertissement « sans claim groups » — premier endroit à regarder devant un 403 inattendu. **Renseigner « Token Claim Name » = `groups`** : le champ « Name » n'est que le nom du mapper dans la console, et un « Token Claim Name » vide n'émet aucun claim, sans erreur nulle part (constaté à la mise en place). `/me` journalise à chaque ouverture de session les groupes reçus et les droits qui en découlent ;
- le rôle client `access`, attribué par role mapping au groupe `/applications/socle`, et le « Client Access Guard » dans le browser flow, comme pour Ancrage : l'accès à l'application est filtré par Keycloak, pas par SOCLE.

**Backend** (`auth.py`) : validation locale du jeton par JWKS mis en cache (PyJWT), audience vérifiée à la main sur `aud` ou `azp` = `KEYCLOAK_APP_CLIENT_ID`. Configuration manquante → 503, jamais une route ouverte.

**Utilisateurs locaux (`t_roles`)** : `user_update`, dans `t_infos_base_site` comme dans `suivi_infos_base_site`, est un `id_role` et une clé étrangère vers `t_roles` — c'était une chaîne « NOM Prénom (672) » écrite par le frontend, convertie par la migration `e2a9c5d71b48`, qui a aussi peuplé `t_roles` des 80 rôles cités (nom entier dans `nom_role`, `uuid_role` vide). Les API exposent `user_update` (l'id) et `auteur` (« NOM Prénom », `Role.nom_complet`) ; le frontend affiche `auteur`. L'auteur est posé par le serveur (`g.utilisateur.id_role`), jamais lu dans la requête.
- `@auth_requise` provisionne l'utilisateur (`provisionner`) et l'expose en `g.utilisateur` ; `/me` (`auth_requise_avec_rafraichissement`) remet à jour nom, prénom et adresse depuis le jeton.
- **L'identité stable est `uuid_role`, le `sub` Keycloak.** À la première requête d'un `sub` inconnu, l'attribut `legacy_id_role` (id UsersHub, posé par la plateforme d'inscription) rattache le compte à sa ligne existante — typiquement une ligne reprise des anciennes signatures. Il est lu dans le jeton si un mapper l'y met, sinon par l'Admin API avec le compte de service `KEYCLOAK_ADMIN_CLIENT_ID`.
- Un compte sans `legacy_id_role` reçoit un id de `t_roles_id_role_seq`, qui part de 1 000 000 pour ne jamais rencontrer un id UsersHub.
- **Admin API injoignable à une première connexion → 503, volontairement** : créer une seconde ligne pour un utilisateur hérité scinderait ses modifications, sans fusion automatique possible ensuite.
- Le nom de colonne `user_update` a été gardé parce que le trigger `log_t_infos_base_site_update` (qui n'est dans aucune migration, comme `update_completion`) le recopie vers `suivi_infos_base_site` et l'exclut du diff. Renommer la colonne casserait l'historique.

`/sites-pour-admin` (« Mes sites ») est protégée et filtrée côté serveur : elle ne renvoie que les réserves que l'utilisateur peut modifier.

Le paramètre de route `questionnaire-simplifie/:id_rn` est le code de la réserve (`RNN41`…), c'est-à-dire la colonne `code` de `site`, et le `<code>` des groupes `/reserves/<code>` — d'où la route `/site/id_local/<id_local>` qui filtre sur `Site.code`. C'est le seul endroit où un site n'est pas adressé par son `slug`.

Les composants métier sont gros et autonomes (`questionnaire-simplifie` ~860 lignes, `synthese-site` ~600, `accueil` ~540) ; les services (`sites`, `nomenclatures`, `parametres`, `contact`) ne sont que des wrappers HTTP sans cache ni state. La logique d'affichage, de carte et de formulaire vit dans les composants.

**Détection de changements.** Angular 22 démarre en zoneless par défaut, mais l'application n'utilise pas les signaux : `app.module.ts` fournit `provideZoneChangeDetection()`. Sans lui, les retours HTTP ne déclenchent plus de rendu et les vues restent vides **sans erreur** — symptôme déroutant, à connaître avant de le retirer. Les composants portent `ChangeDetectionStrategy.Eager`, posé par la migration officielle pour préserver l'ancien comportement.

**TypeScript 6.** `moduleResolution` est en `bundler` : les paquets Angular 22 ne se résolvent pas en `node10`. `baseUrl` est remplacé par `paths` (`src/*`), et `downlevelIteration` supprimé — tous deux refusés par TS 6.

Thème Material : les palettes SOCLE vivent dans `src/styles/_palettes.scss` (partiel sans effet de bord) ; `styles/custom-theme.scss` les consomme pour construire le thème, et les SCSS de composants font `@use 'styles/palettes' as palettes;` puis `palettes.couleur($palette, 500)`. Ne pas ré-importer `custom-theme.scss` depuis un composant : cela réémettrait tout le thème dans chaque feuille.

**La coquille ne se colore pas toute seule.** `core/` style sa navbar, son footer et ses pages d'erreur avec `var(--custom-primary-500)`, une variable CSS que l'application hôte doit déclarer — le thème Sass ne la produit pas. C'est le rôle du mixin `palettes.variables-css`, inclus par `custom-theme.scss`, qui émet `--custom-primary-*` et `--custom-accent-*` sur `:root` à partir des mêmes maps que les palettes. Sans lui la navbar et le pied de page s'affichent sans les couleurs de la plateforme, sans la moindre erreur de compilation.

Cartographie : Leaflet + `Leaflet.Deflate` + proj4/proj4leaflet. Les polygones sont chargés à la demande par emprise (`/sites-dans-bbox?bbox=xmin,ymin,xmax,ymax`, SRID 4326) tandis que les centroïdes de tous les sites sont chargés en une fois (`/sites-simple-centroides`). Exports : `xlsx`, `jspdf`, `html2canvas`/`html-to-image`, `file-saver`.

## Déploiement

La procédure complète est dans [`DEPLOIEMENT.md`](./DEPLOIEMENT.md). Deux points y sont structurants et ne se devinent pas :

- **le rôle applicatif doit posséder les tables.** `ALTER TABLE` exige la propriété, qui ne se délègue pas — contrairement à `TRIGGER` ou `INSERT`. Des tables appartenant à `postgres` et une application connectée comme `socle` font échouer toute migration qui ajoute une colonne ;
- **Alembic joue tout l'`upgrade` dans une seule transaction.** Un échec sur la dernière migration annule les précédentes et `alembic_version` revient à sa valeur de départ : après un échec, relire `flask db current` avant toute réparation manuelle.

## Conventions

- Noms de tables, colonnes et champs métier en français ou en anglais selon l'existant — s'aligner sur la table concernée plutôt que d'uniformiser.
- Côté backend, les routes retournent soit `schema.jsonify(...)`, soit un dict `{type, msg}` (`'success'` / `'bug'`) ; conserver cette forme pour les mutations. Les notifications passent par `core/services/notification.service.ts` (MatSnackBar), ngx-toastr ayant été retiré en Angular 22.
- Branche d'intégration : `dev`, fusionnée vers `main` par pull request.
- Licence AGPL-3.0.
