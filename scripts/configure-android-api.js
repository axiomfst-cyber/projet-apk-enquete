const fs = require('node:fs');
const path = require('node:path');

const apiUrl = process.env.ENQUETE_API_URL;
if (!apiUrl || !/^https:\/\//i.test(apiUrl)) {
  console.error('Définissez ENQUETE_API_URL avec l’URL HTTPS de l’API Render avant la synchronisation Android.');
  process.exit(1);
}
const configPath = path.join(__dirname, '..', 'www', 'api-config.local.js');
fs.writeFileSync(configPath, `window.ENQUETE_API_URL = ${JSON.stringify(apiUrl.replace(/\/$/, ''))};\n`, 'utf8');
console.log('Configuration Android générée dans www/api-config.js.');
