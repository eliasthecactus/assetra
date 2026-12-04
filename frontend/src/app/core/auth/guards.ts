import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { Session } from './session.service';

/** Requires a logged-in principal; otherwise goes to `/setup` (fresh instance) or `/login?next=`. */
export const authGuard: CanActivateFn = async (_route, state) => {
  const session = inject(Session);
  const router = inject(Router);
  if (await session.ensureLoaded()) return true;
  if (await session.isSetupRequired()) return router.createUrlTree(['/setup']);
  return router.createUrlTree(['/login'], { queryParams: { next: state.url } });
};

/** Route `data.permissions: string[]` (all required) and `data.module: string` (must be enabled). */
export const permissionGuard: CanActivateFn = async (route) => {
  const session = inject(Session);
  const router = inject(Router);
  await session.ensureLoaded();
  const perms = (route.data['permissions'] as string[] | undefined) ?? [];
  const anyPerms = (route.data['anyPermissions'] as string[] | undefined) ?? [];
  const module = route.data['module'] as string | undefined;
  if (module && !session.moduleEnabled(module)) return router.createUrlTree(['/not-found']);
  if (!session.has(...perms) || !session.hasAny(anyPerms)) return router.createUrlTree(['/forbidden']);
  return true;
};

/** Pages for anonymous users only (login): logged-in users go home. */
export const anonymousGuard: CanActivateFn = async () => {
  const session = inject(Session);
  const router = inject(Router);
  if (await session.ensureLoaded()) return router.createUrlTree(['/assets']);
  if (await session.isSetupRequired()) return router.createUrlTree(['/setup']);
  return true;
};
