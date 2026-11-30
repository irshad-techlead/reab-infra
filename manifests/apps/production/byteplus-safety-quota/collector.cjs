const { createServer } = require('node:http');
const { createRequire } = require('node:module');

const backendRequire = createRequire('/usr/src/app/package.json');
const { Service } = backendRequire('@byteplus/vcloud-sdk-nodejs');
const {
   getBytePlusAccessKey,
   getBytePlusSecretKey,
} = backendRequire('./dist/byte-plus/utils/byteplus-credentials');

const endpoint = 'ep-20261124115435-fwks9';
const accessKey = getBytePlusAccessKey();
const secretKey = getBytePlusSecretKey();
if (!accessKey || !secretKey) {
   throw new Error('BytePlus management credentials are unavailable');
}

const client = new Service({
   serviceName: 'ark',
   region: 'ap-southeast-1',
   host: 'ark.ap-southeast-1.byteplusapi.com',
   defaultVersion: '2024-01-01',
});
client.setAccessKeyId(accessKey);
client.setSecretKey(secretKey);
const getEndpoint = client.createJSONAPI('GetEndpoint');

const server = createServer(async (request, response) => {
   if (request.method === 'GET' && request.url === '/readyz') {
      response.writeHead(204).end();
      return;
   }
   if (request.method !== 'GET' || request.url !== '/metrics') {
      response.writeHead(404).end();
      return;
   }

   try {
      const result = await getEndpoint({ Id: endpoint }, { timeout: 10000, maxRedirects: 0 });
      const usage = result.Result?.UsageLimit;
      if (result.ResponseMetadata?.Error || result.Result?.Id !== endpoint ||
         usage?.Enabled !== true || !Number.isSafeInteger(usage.Limit) || usage.Limit <= 0 ||
         !Number.isSafeInteger(usage.CurrentUsage) || usage.CurrentUsage < 0) {
         throw new Error('Invalid BytePlus quota reading');
      }

      response.writeHead(200, { 'Content-Type': 'text/plain; version=0.0.4; charset=utf-8' });
      response.end([
         '# HELP reab_byteplus_safety_quota_remaining_tokens Tokens left before the production safety endpoint cap.',
         '# TYPE reab_byteplus_safety_quota_remaining_tokens gauge',
         `reab_byteplus_safety_quota_remaining_tokens ${usage.Limit - usage.CurrentUsage}`,
         '# HELP reab_byteplus_safety_quota_limit_tokens Cumulative token cap for the production safety endpoint.',
         '# TYPE reab_byteplus_safety_quota_limit_tokens gauge',
         `reab_byteplus_safety_quota_limit_tokens ${usage.Limit}`,
         '',
      ].join('\n'));
   } catch {
      response.writeHead(503).end('BytePlus quota reading unavailable\n');
   }
});

server.listen(8080, '0.0.0.0');
