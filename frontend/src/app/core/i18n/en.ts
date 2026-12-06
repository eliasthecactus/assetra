import { Widen } from './widen';
import { adminEn } from './dict/admin';
import { assetsEn } from './dict/assets';
import { authEn } from './dict/auth';
import { connectorsEn } from './dict/connectors';
import { coreEn } from './dict/core';
import { importEn } from './dict/import';
import { ismsEn } from './dict/isms';
import { primengEn } from './dict/primeng';
import { profileEn } from './dict/profile';
import { typesEn } from './dict/types';

/** English source dictionary; every other language must provide the same keys. */
export const en = {
  ...coreEn,
  ...authEn,
  ...connectorsEn,
  assets: assetsEn,
  isms: ismsEn,
  admin: adminEn,
  profile: profileEn,
  types: typesEn,
  import: importEn,
  primeng: primengEn,
};

export type Dictionary = Widen<typeof en>;
