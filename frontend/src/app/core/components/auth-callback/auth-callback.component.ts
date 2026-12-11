import { ChangeDetectionStrategy, Component, inject, OnInit, signal } from '@angular/core';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';

import { AuthService } from '../../auth/auth-service.service';

/**
 * Retour de Keycloak (`/auth/callback`).
 *
 * Échange le code d'autorisation contre les jetons, charge l'utilisateur et
 * ses droits depuis `/me`, puis renvoie vers la page initialement demandée.
 * Le `state` est vérifié avant tout échange : un code arrivé sans le `state`
 * attendu, ou avec un autre, n'est pas le nôtre.
 */
@Component({
  selector: 'app-auth-callback',
  changeDetection: ChangeDetectionStrategy.Eager,
  imports: [MatProgressSpinnerModule, RouterLink],
  template: `
    <div class="callback">
      @if (!erreur()) {
        <p>Connexion en cours…</p>
        <mat-spinner diameter="40"></mat-spinner>
      } @else {
        <p class="erreur">{{ erreur() }}</p>
        <p>Si le problème persiste, écrivez-nous depuis la page <a routerLink="/contacts">Contacts</a>.</p>
        <p><a routerLink="/">Revenir à l'accueil</a></p>
      }
    </div>
  `,
  styles: `
    .callback { text-align: center; margin: 4rem auto; max-width: 40rem; }
    .callback mat-spinner { margin: 0 auto; }
    .erreur { font-weight: bold; }
  `,
})
export class AuthCallbackComponent implements OnInit {
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private auth = inject(AuthService);

  erreur = signal<string | null>(null);

  ngOnInit(): void {
    const params = this.route.snapshot.queryParamMap;
    const code = params.get('code');
    const state = params.get('state');
    const expected = this.auth.expectedState();

    if (params.get('error')) {
      this.echec('La connexion a été refusée ou interrompue.');
      return;
    }
    if (!code) {
      this.echec('Réponse de connexion incomplète.');
      return;
    }
    if (!expected || state !== expected) {
      this.echec('Réponse de connexion inattendue.');
      return;
    }

    const cible = this.auth.consumePostLoginTarget();
    try {
      this.auth.handleOAuthCallback(code).subscribe({
        next: () => this.router.navigateByUrl(cible),
        error: () => this.echec('La session n’a pas pu être ouverte.'),
      });
    } catch {
      this.echec('La session n’a pas pu être ouverte.');
    }
  }

  /** Message à l'écran plutôt que page blanche, et session locale nettoyée. */
  private echec(message: string): void {
    this.auth.clearSession();
    this.erreur.set(message);
  }
}
