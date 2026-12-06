import { Routes } from '@angular/router';
import { permissionGuard } from '../../core/auth/guards';

/** Connector pages (contract "Navigation (since 1.2)"): static core routes shown by permission. */
export const CONNECTOR_ROUTES: Routes = [
  {
    path: '',
    pathMatch: 'full',
    title: 'Connectors · Assetra',
    loadComponent: () => import('./connector-list.page').then((m) => m.ConnectorListPage),
  },
  {
    path: 'new',
    title: 'New connector · Assetra',
    canActivate: [permissionGuard],
    data: { permissions: ['connectors:manage'] },
    loadComponent: () => import('./connector-new.page').then((m) => m.ConnectorNewPage),
  },
  {
    path: 'review',
    title: 'Review queue · Assetra',
    loadComponent: () => import('./review-queue.page').then((m) => m.ReviewQueuePage),
  },
  {
    path: ':id',
    title: 'Connector · Assetra',
    loadComponent: () => import('./connector-detail.page').then((m) => m.ConnectorDetailPage),
  },
  {
    path: ':id/runs/:runId',
    title: 'Connector run · Assetra',
    loadComponent: () => import('./run-detail.page').then((m) => m.RunDetailPage),
  },
];
