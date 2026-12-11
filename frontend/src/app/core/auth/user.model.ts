/**
 * Utilisateur connecté, tel que le renvoie la route `/me` de l'API.
 *
 * Les droits sont calculés par le backend à partir des groupes Keycloak du
 * jeton : `admin` pour le groupe d'administration de SOCLE, `reserves` pour
 * les codes des groupes `/reserves/<code>`. Le frontend ne s'en sert que pour
 * l'affichage ; c'est l'API qui refuse une modification non autorisée.
 */
export interface User {
  /** id_role local (`t_roles`) : id UsersHub hérité, ou ≥ 1 000 000. */
  id_role: number;
  identifiant: string;
  prenom_role: string | null;
  nom_role: string | null;
  email: string | null;
  admin: boolean;
  reserves: string[];
}
