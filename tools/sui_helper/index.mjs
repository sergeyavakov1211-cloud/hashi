import { bech32, bech32m } from 'bech32';
import * as bitcoin from 'bitcoinjs-lib';
import ECPairFactory from 'ecpair';
import * as tinysecp from 'tiny-secp256k1';
import { fetch, ProxyAgent } from 'undici';
import { hkdf } from '@noble/hashes/hkdf.js';
import { sha3_256 } from '@noble/hashes/sha3.js';
import { secp256k1 } from '@noble/curves/secp256k1.js';
import { SuiJsonRpcClient, JsonRpcHTTPTransport } from '@mysten/sui/jsonRpc';
import { Transaction } from '@mysten/sui/transactions';
import { Ed25519Keypair } from '@mysten/sui/keypairs/ed25519';

bitcoin.initEccLib(tinysecp);

const ECPair = ECPairFactory(tinysecp);
const BTC_NETWORK = bitcoin.networks.testnet;
const BTC_CLOCK_OBJECT_ID =
  '0x0000000000000000000000000000000000000000000000000000000000000006';
const CURVE_N = BigInt('0xfffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141');
const FIELD_P = BigInt('0xfffffffffffffffffffffffffffffffffffffffffffffffffffffffefffffc2f');
const INTERNAL_KEY = BigInt('0x50929b74c1a04954b78b4b6035e97a5e078a5a0f28ec96d547bfee9ace803ac0');
const DUST_LIMIT = 546n;
const HEX_64_RE = /^[0-9a-fA-F]{64}$/;
const HEX_66_RE = /^[0-9a-fA-F]{66}$/;

function jsonReplacer(_key, value) {
  return typeof value === 'bigint' ? value.toString() : value;
}

function normalizeProxyUrl(proxyUrl) {
  if (!proxyUrl || !String(proxyUrl).trim()) {
    return null;
  }
  const raw = String(proxyUrl).trim();
  if (raw.startsWith('http://') || raw.startsWith('https://')) {
    return raw;
  }
  return `http://${raw}`;
}

function createFetch(proxyUrl) {
  const normalizedProxy = normalizeProxyUrl(proxyUrl);
  if (!normalizedProxy) {
    return fetch;
  }
  const dispatcher = new ProxyAgent(normalizedProxy);
  return (input, init = {}) => fetch(input, { ...init, dispatcher });
}

function createSuiClient({ suiRpcUrl, proxyUrl }) {
  return new SuiJsonRpcClient({
    transport: new JsonRpcHTTPTransport({
      url: String(suiRpcUrl).trim(),
      fetch: createFetch(proxyUrl),
    }),
  });
}

function ensureHex(input, { allow0x = true } = {}) {
  const raw = String(input ?? '').trim();
  if (!raw) {
    throw new Error('Expected hex string');
  }
  const stripped = allow0x && raw.startsWith('0x') ? raw.slice(2) : raw;
  if (stripped.length % 2 !== 0 || /[^0-9a-fA-F]/.test(stripped)) {
    throw new Error(`Invalid hex string: ${raw}`);
  }
  return stripped.toLowerCase();
}

function hexToBytes(input) {
  return Uint8Array.from(Buffer.from(ensureHex(input), 'hex'));
}

function bytesToHex(bytes) {
  return Buffer.from(bytes).toString('hex');
}

function bigIntFromBytes(bytes) {
  const hex = bytesToHex(bytes);
  return hex ? BigInt(`0x${hex}`) : 0n;
}

function bytesFromBigInt(value, size) {
  const hex = value.toString(16).padStart(size * 2, '0');
  return Uint8Array.from(Buffer.from(hex, 'hex'));
}

function concatBytes(...parts) {
  return Uint8Array.from(Buffer.concat(parts.map((part) => Buffer.from(part))));
}

function sha256d(buffer) {
  return bitcoin.crypto.hash256(buffer);
}

function normalizeSuiAddress(address) {
  const hex = ensureHex(address);
  return `0x${hex.padStart(64, '0')}`;
}

function loadSuiKeypair(suiPrivateKey) {
  const raw = String(suiPrivateKey ?? '').trim();
  if (!raw) {
    throw new Error('suiPrivateKey is empty');
  }
  if (raw.startsWith('suiprivkey')) {
    return Ed25519Keypair.fromSecretKey(raw);
  }
  let hex = raw.startsWith('0x') ? raw.slice(2) : raw;
  if (HEX_66_RE.test(hex) && hex.startsWith('00')) {
    hex = hex.slice(2);
  }
  if (!HEX_64_RE.test(hex)) {
    throw new Error('Unsupported Sui private key format');
  }
  return Ed25519Keypair.fromSecretKey(Uint8Array.from(Buffer.from(hex, 'hex')));
}

function loadBtcKeypair(btcPrivateKey) {
  const raw = String(btcPrivateKey ?? '').trim();
  if (!raw) {
    throw new Error('btcPrivateKey is empty');
  }
  const hex = raw.startsWith('0x') ? raw.slice(2) : raw;
  if (HEX_64_RE.test(hex)) {
    return ECPair.fromPrivateKey(Buffer.from(hex, 'hex'), { network: BTC_NETWORK });
  }
  return ECPair.fromWIF(raw, BTC_NETWORK);
}

function deriveBtcSignetAddress(btcPrivateKey) {
  const keyPair = loadBtcKeypair(btcPrivateKey);
  const payment = bitcoin.payments.p2wpkh({
    pubkey: Buffer.from(keyPair.publicKey),
    network: BTC_NETWORK,
  });
  if (!payment.address) {
    throw new Error('Failed to derive Signet address');
  }
  return payment.address;
}

function compactSize(length) {
  if (length < 253) {
    return Uint8Array.of(length);
  }
  if (length <= 0xffff) {
    return Uint8Array.of(253, length & 0xff, (length >> 8) & 0xff);
  }
  throw new Error('compactSize too large');
}

function taggedHash(tag, data) {
  return bitcoin.crypto.taggedHash(tag, Buffer.from(data));
}

function reconstructCompressedPubkey(mpcPublicKeyBytes) {
  if (!(mpcPublicKeyBytes instanceof Uint8Array) || mpcPublicKeyBytes.length !== 33) {
    throw new Error(`Expected 33-byte MPC public key, got ${mpcPublicKeyBytes?.length ?? 0}`);
  }
  const xLe = mpcPublicKeyBytes.slice(0, 32);
  const parityByte = mpcPublicKeyBytes[32];
  const xHex = Buffer.from(Uint8Array.from([...xLe].reverse())).toString('hex');
  const x = BigInt(`0x${xHex}`);
  const ySquare = (modPow(x, 3n, FIELD_P) + 7n) % FIELD_P;
  const y = modPow(ySquare, (FIELD_P + 1n) / 4n, FIELD_P);
  const yEven = y <= (FIELD_P - 1n) / 2n ? y : FIELD_P - y;
  const isLowBitClear = (parityByte & 0x80) === 0;
  const finalY = ((isLowBitClear ? yEven : FIELD_P - yEven) % 2n === 0n)
    ? yEven
    : FIELD_P - yEven;
  const prefix = finalY % 2n === 0n ? '02' : '03';
  return `${prefix}${xHex}`;
}

function deriveDepositAddressFromMpc(mpcPublicKeyBytes, suiAddress, bitcoinNetwork = 'testnet') {
  const point = secp256k1.Point.fromHex(reconstructCompressedPubkey(mpcPublicKeyBytes));
  const affine = point.toAffine();
  const userBytes = hexToBytes(normalizeSuiAddress(suiAddress));
  const tweakMaterial = concatBytes(bytesFromBigInt(affine.x, 32), userBytes);
  const tweak = bigIntFromBytes(hkdf(sha3_256, tweakMaterial, new Uint8Array(0), new Uint8Array(0), 64)) % CURVE_N;
  const derivedPoint = point.add(secp256k1.Point.BASE.multiply(tweak)).toAffine();
  return taprootScriptAddress(bytesFromBigInt(derivedPoint.x, 32), bitcoinNetwork);
}

function taprootScriptAddress(xOnlyPubkey, bitcoinNetwork = 'testnet') {
  const tapscript = concatBytes(Uint8Array.of(32), xOnlyPubkey, Uint8Array.of(bitcoin.opcodes.OP_CHECKSIG));
  const tapLeaf = taggedHash('TapLeaf', concatBytes(Uint8Array.of(0xc0), compactSize(tapscript.length), tapscript));
  const internalKeyBytes = bytesFromBigInt(INTERNAL_KEY, 32);
  const tweak = bigIntFromBytes(taggedHash('TapTweak', concatBytes(internalKeyBytes, tapLeaf))) % CURVE_N;
  const internalPoint = secp256k1.Point.fromHex(`02${bytesToHex(internalKeyBytes)}`);
  const outputPoint = internalPoint.add(secp256k1.Point.BASE.multiply(tweak)).toAffine();
  const witnessProgram = bytesFromBigInt(outputPoint.x, 32);
  const hrp = bitcoinNetwork === 'mainnet' ? 'bc' : bitcoinNetwork === 'regtest' ? 'bcrt' : 'tb';
  return bech32m.encode(hrp, [1, ...bech32m.toWords(Buffer.from(witnessProgram))]);
}

function decodeWitnessAddress(address) {
  try {
    const decoded = bech32m.decode(address);
    const [version, ...words] = decoded.words;
    const program = Uint8Array.from(bech32m.fromWords(words));
    if (version === 1 && program.length === 32) {
      return Array.from(program);
    }
  } catch {}

  const decoded = bech32.decode(address);
  const [version, ...words] = decoded.words;
  const program = Uint8Array.from(bech32.fromWords(words));
  if (version === 0 && program.length !== 20 && program.length !== 32) {
    throw new Error(`Invalid witness v0 program length: ${program.length}`);
  }
  if (version === 1 && program.length !== 32) {
    throw new Error(`Invalid witness v1 program length: ${program.length}`);
  }
  return Array.from(program);
}

function encodeWitnessAddress(programBytes, bitcoinNetwork = 'testnet') {
  const hrp = bitcoinNetwork === 'mainnet' ? 'bc' : bitcoinNetwork === 'regtest' ? 'bcrt' : 'tb';
  const bytes = Uint8Array.from(programBytes);
  if (bytes.length === 20) {
    return bech32.encode(hrp, [0, ...bech32.toWords(Buffer.from(bytes))]);
  }
  return bech32m.encode(hrp, [1, ...bech32m.toWords(Buffer.from(bytes))]);
}

function modPow(base, exponent, modulus) {
  let value = 1n;
  let power = base % modulus;
  let exp = exponent;
  while (exp > 0n) {
    if (exp % 2n === 1n) {
      value = (value * power) % modulus;
    }
    exp /= 2n;
    power = (power * power) % modulus;
  }
  return value;
}

function _rpcHost(url) {
  try {
    return new URL(url).host;
  } catch {
    return 'rpc';
  }
}

function _bodyPreview(text, maxLen = 420) {
  const s = String(text ?? '');
  if (!s) {
    return '(empty body)';
  }
  return s.length > maxLen ? `${s.slice(0, maxLen)}…` : s;
}

async function readJsonRpc(fetchImpl, url, body, options = {}) {
  const headers = { 'Content-Type': 'application/json' };
  const origin = options.origin;
  if (origin != null && String(origin).trim() !== '') {
    headers.Origin = String(origin).trim();
  }
  const response = await fetchImpl(url, {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
  });
  const text = await response.text();
  let payload;
  try {
    payload = text.trim() ? JSON.parse(text) : null;
  } catch {
    throw new Error(
      `BTC RPC response is not JSON (${_rpcHost(url)}, HTTP ${response.status} ${response.statusText || ''}): ${_bodyPreview(text)}`,
    );
  }
  if (payload && payload.error) {
    throw new Error(payload.error.message || JSON.stringify(payload.error));
  }
  if (!response.ok && payload == null) {
    throw new Error(
      `BTC RPC HTTP ${response.status} (${_rpcHost(url)}): ${_bodyPreview(text)}`,
    );
  }
  return payload?.result;
}

async function fetchJson(fetchImpl, url) {
  const response = await fetchImpl(url);
  if (!response.ok) {
    throw new Error(`HTTP ${response.status} for ${url}`);
  }
  return response.json();
}

async function fetchText(fetchImpl, url, init = {}) {
  const response = await fetchImpl(url, init);
  const text = await response.text();
  if (!response.ok) {
    throw new Error(`HTTP ${response.status} for ${url}: ${text.slice(0, 500)}`);
  }
  return text;
}

function getObjectContent(response) {
  const data = response?.data ?? response?.object ?? null;
  return data?.content ?? null;
}

function extractObjectId(node) {
  if (!node) {
    return null;
  }
  if (typeof node === 'string') {
    return node;
  }
  return (
    node.objectId ??
    node.id?.id ??
    node.id ??
    node.fields?.id?.id ??
    node.fields?.id ??
    null
  );
}

function findProperty(node, propertyName) {
  if (!node || typeof node !== 'object') {
    return null;
  }
  if (Object.prototype.hasOwnProperty.call(node, propertyName)) {
    return node[propertyName];
  }
  for (const value of Object.values(node)) {
    if (Array.isArray(value)) {
      for (const item of value) {
        const found = findProperty(item, propertyName);
        if (found !== null && found !== undefined) {
          return found;
        }
      }
      continue;
    }
    const found = findProperty(value, propertyName);
    if (found !== null && found !== undefined) {
      return found;
    }
  }
  return null;
}

function extractBigInt(value) {
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value === 'bigint') {
    return value;
  }
  if (typeof value === 'number') {
    return BigInt(Math.trunc(value));
  }
  if (typeof value === 'string' && /^-?\d+$/.test(value)) {
    return BigInt(value);
  }
  if (Array.isArray(value)) {
    for (const item of value) {
      const found = extractBigInt(item);
      if (found !== null) {
        return found;
      }
    }
    return null;
  }
  if (typeof value === 'object') {
    if (Object.prototype.hasOwnProperty.call(value, 'U64')) {
      return extractBigInt(value.U64);
    }
    if (Object.prototype.hasOwnProperty.call(value, 'value')) {
      const direct = extractBigInt(value.value);
      if (direct !== null) {
        return direct;
      }
    }
    if (Object.prototype.hasOwnProperty.call(value, 'fields')) {
      return extractBigInt(value.fields);
    }
    for (const inner of Object.values(value)) {
      const found = extractBigInt(inner);
      if (found !== null) {
        return found;
      }
    }
  }
  return null;
}

function findConfigValue(node, targetKey) {
  if (!node || typeof node !== 'object') {
    return null;
  }
  const fields = node.fields ?? node;
  const key = fields.key ?? node.key;
  if (key === targetKey) {
    return extractBigInt(fields.value ?? node.value);
  }
  for (const value of Object.values(node)) {
    if (Array.isArray(value)) {
      for (const item of value) {
        const found = findConfigValue(item, targetKey);
        if (found !== null) {
          return found;
        }
      }
      continue;
    }
    const found = findConfigValue(value, targetKey);
    if (found !== null) {
      return found;
    }
  }
  return null;
}

async function fetchHashiContent(client, objectId) {
  const response = await client.getObject({
    id: objectId,
    options: { showContent: true, showType: true },
  });
  const content = getObjectContent(response);
  if (!content) {
    throw new Error(`Hashi object ${objectId} is not available`);
  }
  return content;
}

async function fetchBitcoinState(client, { packageId, objectId }) {
  const response = await client.getDynamicFieldObject({
    parentId: objectId,
    name: {
      type: `${packageId}::bitcoin_state::BitcoinStateKey`,
      value: { dummy_field: false },
    },
  });
  const content = getObjectContent(response);
  if (!content) {
    return null;
  }
  return content.fields?.value?.fields ?? content.fields?.value ?? content.fields ?? null;
}

async function getHashiConfig(payload) {
  const client = createSuiClient(payload);
  const content = await fetchHashiContent(client, payload.objectId);
  const committeeSet = content.fields?.committee_set?.fields ?? content.fields?.committee_set ?? null;
  const rawMpcPublicKey = committeeSet?.mpc_public_key ?? findProperty(content, 'mpc_public_key');
  const mpcPublicKeyBytes = asByteArray(rawMpcPublicKey);
  const bitcoinDepositMinimum = findConfigValue(content, 'bitcoin_deposit_minimum') ?? 30000n;
  const bitcoinWithdrawalMinimum = findConfigValue(content, 'bitcoin_withdrawal_minimum') ?? 30000n;
  return {
    bitcoinDepositMinimum,
    bitcoinWithdrawalMinimum,
    hashiObjectId: payload.objectId,
    hashiPackageId: payload.packageId,
    hbtcCoinType: `${payload.packageId}::btc::BTC`,
    mpcPublicKeyHex: bytesToHex(mpcPublicKeyBytes),
  };
}

function asByteArray(value) {
  if (value instanceof Uint8Array) {
    return value;
  }
  if (typeof value === 'string') {
    if (value.startsWith('0x')) {
      return hexToBytes(value);
    }
    return Uint8Array.from(Buffer.from(value, 'base64'));
  }
  if (Array.isArray(value)) {
    return Uint8Array.from(value.map((item) => Number(item)));
  }
  throw new Error(`Cannot convert value to bytes: ${typeof value}`);
}

function reverseTxidToMoveAddress(txid) {
  const clean = ensureHex(txid);
  if (clean.length !== 64) {
    throw new Error('BTC txid must be 64 hex chars');
  }
  const bytes = Buffer.from(clean, 'hex');
  return `0x${Buffer.from(bytes.reverse()).toString('hex')}`;
}

async function lookupAllBitcoinVouts({ btcRpcUrl, btcRpcOrigin, txid, address, proxyUrl }) {
  const fetchImpl = createFetch(proxyUrl);
  const result = await readJsonRpc(
    fetchImpl,
    String(btcRpcUrl).trim(),
    {
      jsonrpc: '1.0',
      id: 'hashi-helper-lookup-all-vouts',
      method: 'getrawtransaction',
      params: [String(txid).trim(), true],
    },
    { origin: btcRpcOrigin },
  );
  const utxos = [];
  for (const vout of result?.vout ?? []) {
    if (vout?.scriptPubKey?.address === address) {
      utxos.push({
        vout: Number(vout.n),
        amountSats: BigInt(Math.round(Number(vout.value) * 1e8)),
      });
    }
  }
  return { utxos };
}

async function lookupBitcoinAddressForVout({ btcRpcUrl, btcRpcOrigin, txid, vout, proxyUrl }) {
  const fetchImpl = createFetch(proxyUrl);
  const result = await readJsonRpc(
    fetchImpl,
    String(btcRpcUrl).trim(),
    {
      jsonrpc: '1.0',
      id: 'hashi-helper-lookup-address',
      method: 'getrawtransaction',
      params: [String(txid).trim(), true],
    },
    { origin: btcRpcOrigin },
  );
  return result?.vout?.[Number(vout)]?.scriptPubKey?.address ?? null;
}

async function fetchAddressUtxos({ signetApiBase, address, proxyUrl }) {
  const fetchImpl = createFetch(proxyUrl);
  const url = `${String(signetApiBase).replace(/\/+$/, '')}/address/${address}/utxo`;
  const utxos = await fetchJson(fetchImpl, url);
  if (!Array.isArray(utxos)) {
    throw new Error(`Unexpected UTXO payload for ${address}`);
  }
  return utxos.map((utxo) => ({
    txid: String(utxo.txid),
    vout: Number(utxo.vout),
    value: BigInt(utxo.value),
  }));
}

function buildUnsignedPsbt({ utxos, fromAddress, toAddress, amountSats, changeSats }) {
  const sourceScript = bitcoin.address.toOutputScript(fromAddress, BTC_NETWORK);
  const psbt = new bitcoin.Psbt({ network: BTC_NETWORK });
  for (const utxo of utxos) {
    psbt.addInput({
      hash: utxo.txid,
      index: utxo.vout,
      witnessUtxo: {
        script: sourceScript,
        value: utxo.value,
      },
    });
  }
  psbt.addOutput({
    address: toAddress,
    value: amountSats,
  });
  if (changeSats > 0n) {
    psbt.addOutput({
      address: fromAddress,
      value: changeSats,
    });
  }
  return psbt;
}

function estimateSignedVsize({ utxos, fromAddress, toAddress, includeChange, keyPair }) {
  const psbt = buildUnsignedPsbt({
    utxos,
    fromAddress,
    toAddress,
    amountSats: 10_000n,
    changeSats: includeChange ? 10_000n : 0n,
  });
  for (let i = 0; i < utxos.length; i += 1) {
    psbt.signInput(i, keyPair);
  }
  psbt.finalizeAllInputs();
  // Estimation uses synthetic outputs, so fee sanity checks can false-positive here.
  return psbt.extractTransaction(true).virtualSize();
}

function randomFloat(minValue, maxValue) {
  const low = Number(minValue);
  const high = Number(maxValue);
  if (!Number.isFinite(low) || !Number.isFinite(high)) {
    throw new Error('Invalid percent range');
  }
  if (high < low) {
    return randomFloat(high, low);
  }
  return low + Math.random() * (high - low);
}

async function sendBtcRandom({
  btcPrivateKey,
  toAddress,
  signetApiBase,
  proxyUrl,
  minPercent,
  maxPercent,
  minAmountSats,
  feeRateSatVb,
}) {
  const keyPair = loadBtcKeypair(btcPrivateKey);
  const fromAddress = deriveBtcSignetAddress(btcPrivateKey);
  const utxos = await fetchAddressUtxos({ signetApiBase, address: fromAddress, proxyUrl });
  if (utxos.length === 0) {
    throw new Error(`No spendable UTXOs for ${fromAddress}`);
  }

  const totalBalance = utxos.reduce((sum, utxo) => sum + utxo.value, 0n);
  const feeRate = Number(feeRateSatVb);
  if (!Number.isFinite(feeRate) || feeRate <= 0) {
    throw new Error(`Invalid feeRateSatVb: ${feeRateSatVb}`);
  }

  const selectedPercent = randomFloat(minPercent, maxPercent);
  let targetAmount = BigInt(Math.floor(Number(totalBalance) * (selectedPercent / 100)));
  const minimumAmount = BigInt(minAmountSats);
  if (targetAmount < minimumAmount) {
    targetAmount = minimumAmount;
  }

  const feeWithChange = BigInt(Math.ceil(estimateSignedVsize({
    utxos,
    fromAddress,
    toAddress,
    includeChange: true,
    keyPair,
  }) * feeRate));
  const maxSendWithChange = totalBalance - feeWithChange - DUST_LIMIT;

  let amountSats;
  let changeSats;
  let feeSats;
  if (maxSendWithChange >= minimumAmount) {
    amountSats = targetAmount > maxSendWithChange ? maxSendWithChange : targetAmount;
    feeSats = feeWithChange;
    changeSats = totalBalance - amountSats - feeSats;
  } else {
    const feeNoChange = BigInt(Math.ceil(estimateSignedVsize({
      utxos,
      fromAddress,
      toAddress,
      includeChange: false,
      keyPair,
    }) * feeRate));
    const maxSendNoChange = totalBalance - feeNoChange;
    if (maxSendNoChange < minimumAmount) {
      throw new Error(
        `Insufficient BTC balance: total=${totalBalance} min=${minimumAmount} fee=${feeNoChange}`,
      );
    }
    amountSats = maxSendNoChange;
    feeSats = feeNoChange;
    changeSats = 0n;
  }

  if (amountSats <= 0n) {
    throw new Error('Calculated BTC send amount is zero');
  }

  const psbt = buildUnsignedPsbt({
    utxos,
    fromAddress,
    toAddress,
    amountSats,
    changeSats,
  });
  for (let i = 0; i < utxos.length; i += 1) {
    psbt.signInput(i, keyPair);
  }
  psbt.finalizeAllInputs();
  const txHex = psbt.extractTransaction().toHex();
  const txid = (await fetchText(
    createFetch(proxyUrl),
    `${String(signetApiBase).replace(/\/+$/, '')}/tx`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'text/plain' },
      body: txHex,
    },
  )).trim();

  return {
    sourceAddress: fromAddress,
    txid,
    amountSats,
    feeSats,
    changeSats,
    selectedPercent: Number(selectedPercent.toFixed(4)),
    utxoCount: utxos.length,
  };
}

function getEventByNeedle(response, needle) {
  const events = response?.events ?? [];
  return events.find((event) => String(event.type ?? event.eventType ?? '').includes(needle)) ?? null;
}

function parseMaybeAddress(value) {
  if (!value) {
    return null;
  }
  if (typeof value === 'string') {
    return value;
  }
  if (Array.isArray(value)) {
    return value[0] ?? null;
  }
  if (value.vec && Array.isArray(value.vec)) {
    return value.vec[0] ?? null;
  }
  if (value.fields?.vec && Array.isArray(value.fields.vec)) {
    return value.fields.vec[0] ?? null;
  }
  if (value.value) {
    return parseMaybeAddress(value.value);
  }
  return null;
}

async function submitDeposit({
  suiPrivateKey,
  suiRpcUrl,
  packageId,
  objectId,
  proxyUrl,
  txid,
  utxos,
  recipientAddress,
}) {
  const client = createSuiClient({ suiRpcUrl, proxyUrl });
  const keypair = loadSuiKeypair(suiPrivateKey);
  const tx = new Transaction();
  const normalizedRecipient = normalizeSuiAddress(recipientAddress);
  const moveTxid = reverseTxidToMoveAddress(txid);

  for (const utxo of utxos) {
    const utxoId = tx.moveCall({
      target: `${packageId}::utxo::utxo_id`,
      arguments: [
        tx.pure.address(moveTxid),
        tx.pure.u32(Number(utxo.vout)),
      ],
    });
    const moveUtxo = tx.moveCall({
      target: `${packageId}::utxo::utxo`,
      arguments: [
        utxoId,
        tx.pure.u64(BigInt(utxo.amountSats)),
        tx.pure.option('address', normalizedRecipient),
      ],
    });
    tx.moveCall({
      target: `${packageId}::deposit::deposit`,
      arguments: [
        tx.object(objectId),
        moveUtxo,
        tx.object(BTC_CLOCK_OBJECT_ID),
      ],
    });
  }

  const result = await client.signAndExecuteTransaction({
    transaction: tx,
    signer: keypair,
    options: {
      showEffects: true,
      showEvents: true,
    },
  });
  try {
    await client.waitForTransaction({
      digest: result.digest,
      options: { showEvents: true },
      timeout: 30_000,
      pollInterval: 1_000,
    });
  } catch {}
  return {
    digest: result.digest,
    signerAddress: keypair.toSuiAddress(),
  };
}

async function getDepositStatus({
  suiRpcUrl,
  packageId,
  objectId,
  proxyUrl,
  btcRpcUrl,
  btcRpcOrigin,
  digest,
}) {
  const client = createSuiClient({ suiRpcUrl, proxyUrl });
  let response;
  try {
    response = await client.getTransactionBlock({
      digest,
      options: { showEvents: true },
    });
  } catch {
    return null;
  }
  const event = getEventByNeedle(response, '::deposit::DepositRequestedEvent');
  if (!event) {
    return null;
  }
  const parsed = event.parsedJson ?? event.json ?? {};
  const requestId = parsed.request_id;
  const requestObject = requestId
    ? await client.getObject({ id: requestId, options: { showContent: true, showType: true } })
    : null;
  const requestContent = getObjectContent(requestObject);

  let status = 'unknown';
  let depositQueueSize = null;
  if (!requestContent) {
    status = 'expired';
  } else {
    const bitcoinState = await fetchBitcoinState(client, { packageId, objectId }).catch(() => null);
    const depositQueue = bitcoinState?.deposit_queue?.fields ?? bitcoinState?.deposit_queue ?? null;
    const requestsBag = depositQueue?.requests?.fields ?? depositQueue?.requests ?? null;
    depositQueueSize = requestsBag?.size ?? null;
    const requestsBagId = extractObjectId(depositQueue?.requests);
    if (!requestsBagId) {
      status = 'confirmed';
    } else {
      try {
        const pendingField = await client.getDynamicFieldObject({
          parentId: requestsBagId,
          name: { type: 'address', value: requestId },
        });
        status = getObjectContent(pendingField) ? 'pending' : 'confirmed';
      } catch {
        status = 'confirmed';
      }
    }
  }

  const rawTxid = String(parsed.utxo_id?.txid ?? '').replace(/^0x/, '');
  const btcTxid = rawTxid
    ? Buffer.from(rawTxid, 'hex').reverse().toString('hex')
    : null;
  let btcConfirmations = null;
  if (btcRpcUrl && btcTxid) {
    try {
      const txDetails = await readJsonRpc(
        createFetch(proxyUrl),
        String(btcRpcUrl).trim(),
        {
          jsonrpc: '1.0',
          id: 'hashi-helper-deposit-status-tx',
          method: 'getrawtransaction',
          params: [btcTxid, true],
        },
        { origin: btcRpcOrigin },
      );
      if (txDetails?.confirmations !== undefined && txDetails?.confirmations !== null) {
        btcConfirmations = Number(txDetails.confirmations);
      } else {
        btcConfirmations = 0;
      }
    } catch {}
  }
  let btcDepositAddress = null;
  if (btcRpcUrl && btcTxid && parsed.utxo_id?.vout !== undefined) {
    btcDepositAddress = await lookupBitcoinAddressForVout({
      btcRpcUrl,
      btcRpcOrigin,
      txid: btcTxid,
      vout: parsed.utxo_id.vout,
      proxyUrl,
    }).catch(() => null);
  }

  return {
    requestId,
    amountSats: extractBigInt(parsed.amount ?? requestContent?.fields?.utxo?.fields?.amount ?? 0n),
    derivationPath: parseMaybeAddress(parsed.derivation_path ?? requestContent?.fields?.utxo?.fields?.derivation_path),
    btcTxid,
    btcVout: parsed.utxo_id?.vout ?? requestContent?.fields?.utxo?.fields?.id?.fields?.vout ?? null,
    btcDepositAddress,
    btcConfirmations,
    depositQueueSize: depositQueueSize === null ? null : String(depositQueueSize),
    requesterAddress: parsed.requester_address ?? requestContent?.fields?.sender ?? null,
    timestampMs: String(parsed.timestamp_ms ?? requestContent?.fields?.timestamp_ms ?? ''),
    status,
    suiTxDigest: digest,
  };
}

async function submitWithdrawal({
  suiPrivateKey,
  suiRpcUrl,
  packageId,
  objectId,
  proxyUrl,
  amountSats,
  bitcoinAddress,
}) {
  const client = createSuiClient({ suiRpcUrl, proxyUrl });
  const keypair = loadSuiKeypair(suiPrivateKey);
  const tx = new Transaction();
  const hbtcCoinType = `${packageId}::btc::BTC`;
  const hbtcBalance = tx.balance({
    type: hbtcCoinType,
    balance: BigInt(amountSats),
  });
  tx.moveCall({
    target: `${packageId}::withdraw::request_withdrawal`,
    arguments: [
      tx.object(objectId),
      tx.object(BTC_CLOCK_OBJECT_ID),
      hbtcBalance,
      tx.pure.vector('u8', decodeWitnessAddress(bitcoinAddress)),
    ],
  });
  const result = await client.signAndExecuteTransaction({
    transaction: tx,
    signer: keypair,
    options: {
      showEffects: true,
      showEvents: true,
    },
  });
  try {
    await client.waitForTransaction({
      digest: result.digest,
      options: { showEvents: true },
      timeout: 30_000,
      pollInterval: 1_000,
    });
  } catch {}
  return {
    digest: result.digest,
    signerAddress: keypair.toSuiAddress(),
  };
}

function extractStatusVariant(statusNode) {
  if (!statusNode) {
    return 'unknown';
  }
  if (typeof statusNode.variant === 'string') {
    return statusNode.variant.toLowerCase();
  }
  if (statusNode.fields?.variant) {
    return String(statusNode.fields.variant).toLowerCase();
  }
  const candidates = ['Requested', 'Approved', 'Processing', 'Signed', 'Confirmed'];
  for (const key of candidates) {
    if (Object.prototype.hasOwnProperty.call(statusNode, key)) {
      return key.toLowerCase();
    }
  }
  return 'unknown';
}

function extractConfirmedTxid(statusNode) {
  if (!statusNode) {
    return null;
  }
  const txid = statusNode.fields?.txid ?? statusNode.Confirmed?.txid ?? statusNode.txid ?? null;
  if (!txid || typeof txid !== 'string') {
    return null;
  }
  const raw = txid.replace(/^0x/, '');
  return Buffer.from(raw, 'hex').reverse().toString('hex');
}

async function getWithdrawalStatus({ suiRpcUrl, proxyUrl, digest, bitcoinNetwork = 'testnet' }) {
  const client = createSuiClient({ suiRpcUrl, proxyUrl });
  let response;
  try {
    response = await client.getTransactionBlock({
      digest,
      options: { showEvents: true },
    });
  } catch {
    return null;
  }
  const event = getEventByNeedle(response, '::withdrawal_queue::WithdrawalRequestedEvent');
  if (!event) {
    return null;
  }
  const parsed = event.parsedJson ?? event.json ?? {};
  const requestId = parsed.request_id;
  const requestObject = requestId
    ? await client.getObject({ id: requestId, options: { showContent: true, showType: true } })
    : null;
  const requestContent = getObjectContent(requestObject);
  const statusNode = requestContent?.fields?.status?.fields ?? requestContent?.fields?.status ?? null;
  return {
    requestId,
    btcAmountSats: extractBigInt(parsed.btc_amount ?? requestContent?.fields?.btc_amount ?? 0n),
    bitcoinAddress: parsed.bitcoin_address
      ? encodeWitnessAddress(asByteArray(parsed.bitcoin_address), bitcoinNetwork)
      : encodeWitnessAddress(asByteArray(requestContent?.fields?.bitcoin_address ?? []), bitcoinNetwork),
    requesterAddress: parsed.requester_address ?? requestContent?.fields?.sender ?? null,
    timestampMs: String(parsed.timestamp_ms ?? requestContent?.fields?.timestamp_ms ?? ''),
    status: requestContent ? extractStatusVariant(statusNode) : 'cancelled',
    suiTxDigest: digest,
    btcTxid: requestContent ? extractConfirmedTxid(statusNode) : null,
  };
}

async function deriveAddresses({ suiPrivateKey, btcPrivateKey }) {
  const output = {};
  if (suiPrivateKey) {
    output.suiAddress = loadSuiKeypair(suiPrivateKey).toSuiAddress();
  }
  if (btcPrivateKey) {
    output.btcSignetAddress = deriveBtcSignetAddress(btcPrivateKey);
  }
  return output;
}

const COMMANDS = {
  'derive-addresses': deriveAddresses,
  'get-config': getHashiConfig,
  'generate-deposit-address': async (payload) => {
    const client = createSuiClient(payload);
    const content = await fetchHashiContent(client, payload.objectId);
    const committeeSet = content.fields?.committee_set?.fields ?? content.fields?.committee_set ?? null;
    const mpcPublicKeyBytes = asByteArray(
      committeeSet?.mpc_public_key ?? findProperty(content, 'mpc_public_key'),
    );
    return {
      address: deriveDepositAddressFromMpc(
        mpcPublicKeyBytes,
        payload.recipientAddress,
        payload.bitcoinNetwork ?? 'testnet',
      ),
      mpcPublicKeyHex: bytesToHex(mpcPublicKeyBytes),
    };
  },
  'lookup-all-bitcoin-vouts': lookupAllBitcoinVouts,
  'send-btc-random': sendBtcRandom,
  'submit-deposit': submitDeposit,
  'get-deposit-status': getDepositStatus,
  'submit-withdrawal': submitWithdrawal,
  'get-withdrawal-status': getWithdrawalStatus,
};

async function readStdin() {
  let data = '';
  for await (const chunk of process.stdin) {
    data += chunk;
  }
  return data;
}

async function main() {
  const command = process.argv[2];
  if (!command || !COMMANDS[command]) {
    throw new Error(`Unknown command: ${command ?? '<empty>'}`);
  }
  const rawInput = (await readStdin()).trim();
  const payload = rawInput ? JSON.parse(rawInput) : {};
  const result = await COMMANDS[command](payload);
  await new Promise((resolve, reject) => {
    process.stdout.write(`${JSON.stringify(result, jsonReplacer)}\n`, (error) => {
      if (error) {
        reject(error);
        return;
      }
      resolve();
    });
  });
  process.exit(0);
}

main().catch((error) => {
  const stack = error?.stack || String(error);
  process.stderr.write(`${stack}\n`);
  process.exit(1);
});
