import { Dictionary } from './en';
import { adminDe } from './dict/admin';
import { assetsDe } from './dict/assets';
import { authDe } from './dict/auth';
import { connectorsDe } from './dict/connectors';
import { coreDe } from './dict/core';
import { importDe } from './dict/import';
import { ismsDe } from './dict/isms';
import { primengDe } from './dict/primeng';
import { profileDe } from './dict/profile';
import { typesDe } from './dict/types';

/** German (Swiss orthography: "ss" instead of "ß"). */
export const de: Dictionary = {
  ...coreDe,
  ...authDe,
  ...connectorsDe,
  assets: assetsDe,
  isms: ismsDe,
  admin: adminDe,
  profile: profileDe,
  types: typesDe,
  import: importDe,
  primeng: primengDe,
};
