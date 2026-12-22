import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (path) => readFileSync(new URL(`../${path}`, import.meta.url), 'utf8');
const { version } = JSON.parse(read('package.json'));
const major = version.split('.')[0];

test('every part of the release carries the same version', () => {
  const gradle = read('android/app/build.gradle');
  assert.match(gradle, new RegExp(`versionName "${version}"`));
  assert.equal(JSON.parse(read('package-lock.json')).version, version);
  assert.match(read('../backend/app/config.py'), new RegExp(`APP_VERSION = "${version}"`));
});

test('the Android update installs over V4: same app id, higher version code', () => {
  const gradle = read('android/app/build.gradle');
  assert.match(gradle, /applicationId "com\.stockyari\.v4"/);
  assert.ok(Number(gradle.match(/versionCode (\d+)/)[1]) > 2, 'V4.6 shipped with version code 2');
});

test('names people see say the current major version and no older one', () => {
  for (const path of ['index.html', 'dist/index.html', 'public/manifest.json', 'dist/manifest.json', 'public/icon.svg',
    'capacitor.config.ts', 'android/app/src/main/res/values/strings.xml', '../.github/workflows/ci-and-apk.yml']) {
    const text = read(path);
    assert.match(text, new RegExp(`(StockYari|SY)[ _]V${major}\\b`), path);
    assert.doesNotMatch(text, /(StockYari|SY)[ _]V[1-4]\b/, path);
  }
});

test('the CI artifact, release tag and APK file name agree', () => {
  const workflow = read('../.github/workflows/ci-and-apk.yml');
  assert.ok(workflow.includes(`StockYari_V${major}_Debug.apk`));
  assert.ok(workflow.includes(`tag_name: v${version}-latest`));
});
