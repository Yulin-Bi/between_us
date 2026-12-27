import { readFileSync, writeFileSync } from 'node:fs';

// Keep native link schemes aligned with each application ID.
const path = 'android/app/src/main/AndroidManifest.xml';
let manifest = readFileSync(path, 'utf8');
const routes = [
  { host: 'auth', path: '/callback' },
  { host: 'join' },
];
for (const route of routes) {
  const data = `android:scheme="\${applicationId}" android:host="${route.host}"`;
  if (manifest.includes(data)) continue;
  if (!manifest.includes('</activity>')) throw new Error('Main activity missing from AndroidManifest.xml');
  const filter = `
            <intent-filter>
                <action android:name="android.intent.action.VIEW" />
                <category android:name="android.intent.category.DEFAULT" />
                <category android:name="android.intent.category.BROWSABLE" />
                <data ${data}${route.path ? ` android:path="${route.path}"` : ''} />
            </intent-filter>
        `;
  manifest = manifest.replace('</activity>', filter + '</activity>');
}
writeFileSync(path, manifest);
