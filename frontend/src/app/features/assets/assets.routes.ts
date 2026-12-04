import { Routes } from '@angular/router';
import { permissionGuard } from '../../core/auth/guards';
import { unsavedChangesGuard } from './asset-form.page';

export const ASSET_ROUTES: Routes = [
  {
    path: '',
    title: 'Assets · Assetra',
    loadComponent: () => import('./asset-list.page').then((m) => m.AssetListPage),
  },
  {
    path: 'new',
    title: 'New asset · Assetra',
    canActivate: [permissionGuard],
    canDeactivate: [unsavedChangesGuard],
    data: { permissions: ['assets:write'] },
    loadComponent: () => import('./asset-form.page').then((m) => m.AssetFormPage),
  },
  {
    path: ':id',
    title: 'Asset · Assetra',
    loadComponent: () => import('./asset-detail.page').then((m) => m.AssetDetailPage),
  },
  {
    path: ':id/edit',
    title: 'Edit asset · Assetra',
    canActivate: [permissionGuard],
    canDeactivate: [unsavedChangesGuard],
    data: { permissions: ['assets:write'] },
    loadComponent: () => import('./asset-form.page').then((m) => m.AssetFormPage),
  },
];
