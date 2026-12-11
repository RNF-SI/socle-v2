import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { of } from 'rxjs';
import { map, switchMap } from 'rxjs/operators';

import { AuthService } from './auth-service.service';

/**
 * Garde des routes qui exigent une session.
 *
 * Il n'y a plus de formulaire de connexion à ouvrir : on renvoie directement
 * vers Keycloak, en lui confiant l'URL demandée pour y revenir ensuite.
 */
export const authGuard: CanActivateFn = (_route, state) => {
  const authService = inject(AuthService);
  return authService.restoreSession().pipe(
    switchMap((ok) => {
      if (ok && authService.getCurrentUser()) {
        return of(true);
      }
      return authService.beginKeycloakLogin$(state.url).pipe(map(() => false));
    })
  );
};

/**
 * Garde du questionnaire d'une réserve : exige une session et un droit
 * d'édition sur la réserve `:id_rn` (le `code` du site).
 *
 * Le droit est celui que `/me` a lu dans les groupes Keycloak. L'API refait
 * de toute façon le contrôle à l'enregistrement.
 */
export const reserveGuard: CanActivateFn = (route, state) => {
  const authService = inject(AuthService);
  const router = inject(Router);
  return authService.restoreSession().pipe(
    switchMap((ok) => {
      if (!ok || !authService.getCurrentUser()) {
        return authService.beginKeycloakLogin$(state.url).pipe(map(() => false));
      }
      if (authService.peutEditer(route.paramMap.get('id_rn'))) {
        return of(true);
      }
      return of(router.createUrlTree(['/non-autorise']));
    })
  );
};

/**
 * Garde de la route `/login`, qui remplace l'ancienne boîte de dialogue.
 *
 * La saisie des identifiants a lieu sur Keycloak : la route n'est jamais
 * activée, elle déclenche la redirection — ou renvoie à l'accueil celui qui
 * est déjà connecté.
 */
export const loginRedirect: CanActivateFn = () => {
  const auth = inject(AuthService);
  const router = inject(Router);
  return auth.restoreSession().pipe(
    switchMap((ok) => {
      if (ok) {
        return of(router.createUrlTree(['/']));
      }
      // Ne pas passer /login comme cible : le retour relancerait ce garde en
      // boucle après le passage par Keycloak.
      return auth.beginKeycloakLogin$().pipe(map(() => false));
    })
  );
};

/**
 * Garde de la route `/logout` : déconnecte et renvoie à l'accueil.
 *
 * La déconnexion part vers le point de terminaison OIDC du realm, pour fermer
 * aussi la session Keycloak — sans quoi un nouveau clic sur « se connecter »
 * reconnecterait silencieusement la même personne.
 */
export const logoutLink: CanActivateFn = () => {
  const auth = inject(AuthService);
  if (auth.authenticated) {
    auth.logout();
  }
  return inject(Router).createUrlTree(['/']);
};
