import { provideHttpClient, withInterceptors, withXsrfConfiguration } from '@angular/common/http';
import {
  ApplicationConfig,
  inject,
  provideAppInitializer,
  provideBrowserGlobalErrorListeners,
  provideZonelessChangeDetection,
} from '@angular/core';
import { provideRouter, withComponentInputBinding, withInMemoryScrolling, withRouterConfig } from '@angular/router';
import { ConfirmationService, MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { routes } from './app.routes';
import { problemInterceptor } from './core/http/interceptors';
import { I18n } from './core/i18n/i18n.service';
import { AssetraPreset } from './ui/theme/preset';
import { DARK_CLASS, ThemeService } from './ui/theme/theme.service';

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    provideZonelessChangeDetection(),
    provideRouter(
      routes,
      withComponentInputBinding(),
      withInMemoryScrolling({ scrollPositionRestoration: 'enabled' }),
      withRouterConfig({ paramsInheritanceStrategy: 'always' }),
    ),
    provideHttpClient(
      withXsrfConfiguration({ cookieName: 'XSRF-TOKEN', headerName: 'X-XSRF-TOKEN' }),
      withInterceptors([problemInterceptor]),
    ),
    providePrimeNG({
      ripple: false,
      theme: {
        preset: AssetraPreset,
        options: { darkModeSelector: `.${DARK_CLASS}`, cssLayer: false },
      },
    }),
    MessageService,
    ConfirmationService,
    provideAppInitializer(() => {
      inject(ThemeService);
      inject(I18n);
    }),
  ],
};
