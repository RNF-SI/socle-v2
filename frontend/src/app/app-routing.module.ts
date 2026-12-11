import { NgModule } from '@angular/core';
import { RouterModule, Routes } from '@angular/router';
import { AccueilComponent } from './components/accueil/accueil.component';
import { AideComponent } from './components/aide/aide.component';
import { ContactsComponent } from './components/contacts/contacts.component';
import { ExplorerComponent } from './components/explorer/explorer.component';
import { LiensComponent } from './components/liens/liens.component';
import { MessitesComponent } from './components/mes-sites/mes-sites.component';
import { QuestionnaireSimplifieComponent } from './components/site/questionnaire-simplifie/questionnaire-simplifie.component';
import { SyntheseSiteComponent } from './components/site/synthese-site/synthese-site.component';
import { AccessDeniedComponent } from './core/components/access-denied/access-denied.component';
import { AuthCallbackComponent } from './core/components/auth-callback/auth-callback.component';
import { NavHomeComponent } from './core/components/nav-home/nav-home.component';
import { NotFoundComponent } from './core/components/not-found/not-found.component';
import { authGuard, loginRedirect, logoutLink, reserveGuard } from './core/auth/auth-guard.service';


const routes: Routes = [
  {
    path: '',
    component: NavHomeComponent,
    children: [
      // /login et /logout ne s'activent jamais : leurs gardes redirigent vers
      // Keycloak, puis vers l'accueil.
      {
        path: 'logout',
        canActivate: [logoutLink],
        children: []
      },
      {
        path: 'login',
        canActivate: [loginRedirect],
        children: []
      },
      {
        path: 'auth/callback',
        component: AuthCallbackComponent
      },
      {
        path: '',
        component: AccueilComponent
      },
      {
        path: 'aide',
        component: AideComponent
      },
      {
        path: 'A propos',

        component: LiensComponent
      },
      {
        path: 'explorer',
        component: ExplorerComponent,
      },
      {
        path: 'site/:slug',
        component: SyntheseSiteComponent
      },

      {
        path: 'questionnaire-simplifie/:id_rn',
        component: QuestionnaireSimplifieComponent,
        canActivate: [reserveGuard]
      },
      {
        path: 'mes-sites',
        component: MessitesComponent,
        canActivate: [authGuard]
      },
      {
        path: 'contacts',
        component: ContactsComponent
      },
      {
        path: 'non-autorise',
        component: AccessDeniedComponent
      },
      {
        path: '**',
        pathMatch: 'full',
        component: NotFoundComponent
      }





    ]
  }
];

@NgModule({
  imports: [RouterModule.forRoot(routes)],
  exports: [RouterModule]
})
export class AppRoutingModule { }

export const routing = RouterModule.forRoot(routes);
