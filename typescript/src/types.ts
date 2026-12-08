// Wire types for the Hashlock Markets developer API (/v1). Base-unit amounts are strings (integers in the
// asset's smallest unit — sats for BTC, 1e6 for USDT). Chain families, as the API names them:
// 'evm' | 'tvm' (TRON) | 'bitcoin' | 'svm' (Solana).

export type Scope = 'read' | 'taker' | 'maker';
export type Direction = 'sell_base' | 'buy_base';
export type LegKey = 'a' | 'b';

export interface Me {
  userId: string;
  scopes: Scope[];
  /** The account's username — `setProfile`, or Account › Profile in the app. Null = none. */
  handle: string | null;
  /** Whether the other side of a deal sees `handle`, and the account's record beside it. */
  handlePublic: boolean;
  /** Per chain family: the address this account signed in with (where it is paid), and the addresses proven by signature. */
  wallets: Record<'evm' | 'tron' | 'bitcoin' | 'solana', { login: string | null; proven: string[] }>;
}

export interface Asset {
  id: string;
  chain: string; // 'ethereum' | 'tron' | 'bitcoin' | …
  symbol: string;
  decimals: number;
  address: string | null; // token contract; null = native coin
  isNative?: boolean;
  enabled?: boolean;
  /** When Hashlock fetched the token's logo (null = none); the image is on the web host, not the API host:
   *  `https://hashlock.markets/api/assets/{id}/logo?v=<this as epoch ms>`. */
  logoAt?: string | null;
  logoAnimated?: boolean;
}

export interface Rfq {
  id: string;
  direction: Direction;
  baseAssetId: string;
  baseAmount: string;
  quoteAssetId: string;
  askAmount?: string | null;
  status: string;
  visibility?: 'public' | 'private';
  targetAddress?: string | null;
  creatorId?: string;
  createdAt?: string;
  expiresAt?: string;
  /** Set on a direct offer to your account. {@link HashlockClient.declineOffer} declines it for good, answered or not. */
  forYou?: true;
  /** On a direct offer to you: the sender's public name (null while it hides it), its picture, and its record beside that name. */
  from?: { name: string | null; picture: Picture | null; stats: Reputation | null } | null;
  /** On a direct offer you sent: its recipient's public name now, null while they hide it. */
  toName?: string | null;
}

/** An account's picture: a generated style from a seed, or its own photo. */
export type Picture = { style: string; seed: string } | { photo: string };

/** An account's record over all its swaps. Times are in seconds; `since` is the month it started trading. */
export interface Reputation {
  swaps: number;
  deals: number;
  walkedAway: number;
  fundSeconds: number | null;
  revealSeconds: number | null;
  fundSamples: number;
  revealSamples: number;
  since: string | null;
}

export interface CreateRfqInput {
  direction: Direction;
  baseAssetId: string;
  baseAmount: string;
  quoteAssetId: string;
  ttlSeconds: number;
  askAmount?: string;
  visibility?: 'public' | 'private';
  targetAddress?: string;
}

/** The other party's ids here (`makerId`, `takerId`, `pendingBy`) are an alias for this deal; yours is your own id. */
export interface Thread {
  id: string;
  rfqId: string;
  makerId: string;
  takerId: string;
  status: string;
  currentQuoteAmount?: string | null;
  pendingAmount?: string | null;
  pendingBy?: string | null;
  takerAccepted?: boolean;
  makerAccepted?: boolean;
  /** The other party's account name when they show it, else null. Carried by {@link HashlockClient.getThread}. */
  counterpartyName?: string | null;
  /** The deal's page on the web app — where a person accepts as the initiator (the browser makes and keeps the secret), funds, claims and refunds. */
  dealUrl?: string;
  updatedAt?: string;
}

/** A Bitcoin escrow output: what a claim or refund spends. `value` in sats. */
export interface FundOutpoint {
  txid: string;
  vout: number;
  value: number;
}

/** The other party's ids here (`makerId`, `takerId`, `initiatorUserId`) are an alias for this deal; yours is your own
 *  id, so compare with `me()` to tell your side. */
export interface Swap {
  id: string;
  threadId: string;
  // agreed → initiator_funded → counterparty_funded → initiator_claimed → counterparty_claimed; or refunding → refunded,
  // half_settled (one leg claimed, the other refunded), expired, failed
  status: string;
  hashlock: string;
  makerId: string;
  takerId: string;
  initiatorUserId: string;
  feeAssetId?: string | null;
  feeAmount?: string | null;
  aChain: string;
  aAssetId: string;
  aAmount: string;
  aHtlcAddress?: string | null;
  aRedeemScript?: string | null;
  aPayoutAddress?: string | null;
  /** Bitcoin: where this leg's claim pays — the receiver's wallet unless they named another address. */
  aClaimTo?: string | null;
  aRefundAddress?: string | null;
  aTimelock: string;
  aFundTx?: string | null;
  /** Bitcoin: the funding outputs a claim or refund spends. */
  aFundOutpoints?: FundOutpoint[] | null;
  aClaimTx?: string | null;
  bChain: string;
  bAssetId: string;
  bAmount: string;
  bHtlcAddress?: string | null;
  bRedeemScript?: string | null;
  bPayoutAddress?: string | null;
  /** Bitcoin: where this leg's claim pays — the receiver's wallet unless they named another address. */
  bClaimTo?: string | null;
  bRefundAddress?: string | null;
  bTimelock: string;
  bFundTx?: string | null;
  /** Bitcoin: the funding outputs a claim or refund spends. */
  bFundOutpoints?: FundOutpoint[] | null;
  bClaimTx?: string | null;
  /** The deal's page on the web app — where a person accepts as the initiator (the browser makes and keeps the secret), funds, claims and refunds. */
  dealUrl?: string;
}

/** A page of results plus the opaque cursor for the next page (null = last page). */
export interface Page<T> {
  items: T[];
  nextCursor: string | null;
}

// ── Settlement builders: chain-specific UNSIGNED material. Sign with your own key/HSM, then broadcast. ──

/** EVM: unsigned transactions to sign (eip1559) and send raw. */
export interface EvmBuild {
  chain: string;
  family: 'evm';
  /** Absent when the server has no chain id configured — not null. */
  chainId?: number;
  sign: 'evm-tx';
  txs: Array<{ to: string; data: string; value?: string }>;
}
/**
 * Bitcoin funding: pay this P2WSH exactly `amountSats` from your BTC wallet.
 *
 * `feePayTo`/`feeAmountSats` appear when the protocol fee falls on this leg, and the leg does not
 * count as funded until BOTH are paid — in one transaction if your wallet can, otherwise as a second
 * transfer from the same wallet. There is no contract on this rail to take the fee for you.
 */
export interface BtcPaymentBuild {
  chain: string;
  family: 'bitcoin';
  sign: 'btc-payment';
  /**
   * The HTLC's P2WSH — NULL until the escrow can be derived, which needs both sides' Bitcoin pubkeys.
   * The funding build answers anyway in that state, so check it before paying; a claim or refund of the
   * same leg errors instead of building.
   */
  payTo: string | null;
  amountSats: string;
  feePayTo?: string;
  feeAmountSats?: string;
  note?: string;
}
/**
 * Bitcoin claim/refund: a PSBT sweeping the escrow, and one sighash per swept input. Sign EACH with
 * secp256k1 (the same key), then `broadcast('bitcoin', { psbtBase64, signaturesHex, preimageHex })` —
 * the witness is assembled server-side, and the presence of `preimageHex` is what selects the claim
 * branch over the refund one. A refund is only relayable once the chain's MEDIAN TIME PAST has passed
 * the timelock, which trails real time by roughly an hour.
 */
export interface BtcSighashBuild {
  chain: string;
  family: 'bitcoin';
  sign: 'btc-sighash';
  psbtBase64: string;
  /** One per swept input, in order. `sighashHex` is the first, for the single-input case. */
  sighashHexes: string[];
  sighashHex: string;
  toAddress: string;
  amountSats: number;
  feeSats: number;
  preimageHex?: string; // claim only — pass it straight back to broadcast
  /** Refund only: a node rejects the spend until the chain's median time past has gone by this. */
  timelockUnix?: number;
  note?: string;
}
/**
 * TRON: unsigned transaction objects — sign each by its txID (secp256k1) and broadcast.
 *
 * `family` is `'tvm'`, which is what the API's chain registry calls this family and therefore what the
 * wire carries. This said `'tron'` until 0.5.0, so a `build.family === 'tron'` branch never ran.
 */
export interface TronBuild {
  chain: string;
  family: 'tvm';
  sign: 'tron-txid';
  transactions: Array<{ transaction: unknown; txID: string }>;
}
/**
 * Solana: one transaction, already assembled, needing one signature. The escrow ADDRESS is a hash of
 * the agreed terms, so nothing in it is yours to choose — sign the base64 with the funder key (a claim
 * is signed by the recipient) and pass the result to `broadcast('solana', signed)`. The blockhash
 * expires in about a minute; build again if it does.
 */
export interface SolanaBuild {
  chain: string;
  family: 'svm';
  sign: 'solana-tx';
  escrow: string;
  transactionBase64: string;
  blockhash: string;
  lastValidBlockHeight: number;
  /** Refund only: the program refuses before it. */
  timelockUnix?: number;
  note?: string;
}
export type SettlementBuild = EvmBuild | BtcPaymentBuild | BtcSighashBuild | SolanaBuild | TronBuild;

/**
 * A Bitcoin leg's spend to PRE-SIGN ({@link HashlockClient.buildPresign}): the leg's receiver signs its claim, the
 * initiator its own leg's refund. A sighash does not cover the witness, so a claim is signed without the secret.
 * Sign every `sighashHexes` entry of each level with `signerPubkeyHex`'s key and send them back with
 * {@link HashlockClient.storePresign}; the keeper broadcasts the level the fee market needs — a claim once the secret
 * is revealed, a refund once the deal cannot complete and the median time past is beyond the timelock.
 */
export interface BtcPresignBuild {
  chain: string;
  family: 'bitcoin';
  sign: 'btc-sighash';
  kind: 'claim' | 'refund';
  toAddress: string;
  /** The key that signs this branch. */
  signerPubkeyHex: string;
  /** Claim only — the same key as `signerPubkeyHex`. */
  receiverPubkeyHex?: string;
  /** The escrow outputs every level spends. */
  inputs: FundOutpoint[];
  /** Up to three fee levels, each its own PSBT. */
  levels: Array<{ feeSats: number; psbtBase64: string; sighashHexes: string[] }>;
}
/** The signed levels for {@link HashlockClient.storePresign}: one signature per input, in order. */
export interface BtcPresignInput {
  kind: 'claim' | 'refund';
  toAddress: string;
  levels: Array<{ feeSats: number; psbtBase64: string; signaturesHex: string[] }>;
}

export interface Webhook {
  id: string;
  url: string;
  events: string[];
  enabled: boolean;
  lastDeliveryAt?: string | null;
  lastStatus?: number | null;
  createdAt?: string;
}
export type WebhookEvent =
  | 'quote.created'
  | 'proposal.created'
  | 'terms.accepted'
  | 'message.created'
  | 'rfq.expired'
  | 'rfq.declined'
  | 'thread.closed'
  | 'thread.reopened'
  | 'swap.agreed'
  | 'swap.funded'
  | 'secret.revealed'
  | 'swap.settled'
  | 'swap.refunded'
  | 'swap.half_settled';
