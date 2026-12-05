# Assetra

This project was generated using [Angular CLI](https://github.com/angular/angular-cli) version 21.2.31.

## Development server

To start a local development server, run:

```bash
ng serve
```

Once the server is running, open your browser and navigate to `http://localhost:4200/`. The application will automatically reload whenever you modify any of the source files.

## Code scaffolding

Angular CLI includes powerful code scaffolding tools. To generate a new component, run:

```bash
ng generate component component-name
```

For a complete list of available schematics (such as `components`, `directives`, or `pipes`), run:

```bash
ng generate --help
```

## Building

To build the project run:

```bash
ng build
```

This will compile your project and store the build artifacts in the `dist/` directory. By default, the production build optimizes your application for performance and speed.

## Running unit tests

To execute unit tests with the [Vitest](https://vitest.dev/) test runner, use the following command:

```bash
ng test
```

## Running end-to-end tests

The Playwright suite in `e2e/` runs against the real backend (`uv run assetra serve` in `../backend`, fresh
temporary SQLite database per run) serving the production build:

```bash
npm run build
E2E_PORT=8599 npx playwright test
```

`E2E_PORT` defaults to 8000. The suites run in one worker and in order: setup wizard, login, then admin, assets,
bulk edit, import, ISMS (including the four-eyes approval with a second account created through
`assetra create-break-glass`) and the type designer.

## Additional Resources

For more information on using the Angular CLI, including detailed command references, visit the [Angular CLI Overview and Command Reference](https://angular.dev/tools/cli) page.
