const https = require('https');
https.get('https://registry.npmjs.org/@mysten%2fsui', r => {
  let d = '';
  r.on('data', c => d += c);
  r.on('end', () => {
    const p = JSON.parse(d);
    const v = p.versions['2.23.2'];
    console.log('exports:', JSON.stringify(v.exports, null, 2));
  });
});
