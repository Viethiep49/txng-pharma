"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { apiGet, errorMessage } from "@/lib/api";
import { decodeLog, eventSummary, type DecodedEvent } from "@/lib/chainlog";

type ChainInfo = {
  rpc_url: string; chain_id: number | null; contracts: Record<string, string | null> | null;
};
type ChainLog = { address: string; topics: string[]; data: string; transactionHash: string; blockNumber: string; transactionIndex: string };
type TxRow = { hash: string; block: number; txIndex: number; events: DecodedEvent[]; receipt: any };
type BlockRow = { number: string; hash: string; timestamp: string; transactions?: string[]; gasUsed: string };
type Receipt = { blockNumber: string; from?: string; to?: string; gasUsed: string; logs?: { topics?: string[]; data?: string }[]; status?: string };

function short(h?: string | null): string {
  const s = String(h || "");
  return s.length > 18 ? s.slice(0, 10) + "…" + s.slice(-8) : s;
}
const hexNum = (n: number) => "0x" + BigInt(n).toString(16);

async function rpc(rpcUrl: string, method: string, params: unknown[]): Promise<any> {
  const resp = await fetch(rpcUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }),
  });
  const json = await resp.json();
  if (json.error) throw new Error(json.error.message || JSON.stringify(json.error));
  return json.result;
}

function badgeFor(type: string) {
  if (type === "RootAnchored") return <span className="badge green">Neo Merkle</span>;
  if (type === "DeviceRegistered") return <span className="badge">Đăng ký thiết bị</span>;
  if (type === "RecallPublished") return <span className="badge red">Thu hồi lô</span>;
  return <span className="badge gray">Khác</span>;
}

function EventDetail({ ev }: { ev: DecodedEvent | null }) {
  if (!ev) return <div className="empty">Log không thuộc 3 sự kiện đã biết.</div>;
  if (ev.type === "RootAnchored") {
    return (
      <div className="chain-event">
        <div className="ev-head">{badgeFor(ev.type)} RootAnchored #{ev.id}</div>
        <div className="ev-body"><b>root:</b> <span className="mono">{ev.root}</span><br /><b>eventCount:</b> {ev.event_count}<br /><b>submitter:</b> <span className="mono">{ev.submitter}</span></div>
      </div>
    );
  }
  if (ev.type === "DeviceRegistered") {
    return (
      <div className="chain-event">
        <div className="ev-head">{badgeFor(ev.type)} DeviceRegistered</div>
        <div className="ev-body"><b>deviceId:</b> <span className="mono">{ev.device_id}</span><br /><b>pubKeyHash:</b> <span className="mono">{ev.pub_key_hash}</span><br /><b>owner:</b> <span className="mono">{ev.owner}</span><br /><b>metadata:</b> {ev.metadata}</div>
      </div>
    );
  }
  if (ev.type === "RecallPublished") {
    return (
      <div className="chain-event">
        <div className="ev-head">{badgeFor(ev.type)} RecallPublished #{ev.id}</div>
        <div className="ev-body"><b>lotHash:</b> <span className="mono">{ev.lot_hash}</span><br /><b>mức:</b> {ev.level} · <b>issuer:</b> <span className="mono">{ev.issuer}</span><br /><b>lý do:</b> {ev.reason}<br /><b>văn bản:</b> {ev.document_no}</div>
      </div>
    );
  }
  return (
    <div className="chain-event">
      <div className="ev-head">{badgeFor(ev.type)}</div>
      <div className="ev-body">{ev.error}<br /><span className="mono">{ev.raw_data}</span></div>
    </div>
  );
}

export default function ChainView({ txHash }: { txHash?: string }) {
  const [info, setInfo] = useState<ChainInfo | null>(null);
  const [blocks, setBlocks] = useState<BlockRow[]>([]);
  const [txs, setTxs] = useState<TxRow[]>([]);
  const [detail, setDetail] = useState<{ receipt: Receipt; block: BlockRow | null; events: (DecodedEvent | null)[] } | null>(null);
  const [detailMsg, setDetailMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const inf = await apiGet<ChainInfo>("/api/chain/info");
        if (cancelled) return;
        setInfo(inf);
        if (!inf.contracts) {
          setError("Chưa cấu hình hợp đồng (chain ở chế độ chưa kết nối). Mở /chain từ stack có Anvil.");
          return;
        }
        if (txHash) {
          const receipt = (await rpc(inf.rpc_url, "eth_getTransactionReceipt", [txHash])) as Receipt | null;
          if (cancelled) return;
          if (!receipt) { setDetailMsg("Không tìm thấy giao dịch này trên chain hiện tại."); return; }
          const block = (await rpc(inf.rpc_url, "eth_getBlockByNumber", [receipt.blockNumber, false])) as BlockRow | null;
          if (cancelled) return;
          const events = (receipt.logs || []).map((l) => decodeLog(l)).filter((e): e is DecodedEvent => e !== null);
          setDetail({ receipt, block, events });
          return;
        }
        const latest = parseInt(await rpc(inf.rpc_url, "eth_blockNumber", []), 16);
        const bs: BlockRow[] = [];
        for (let n = latest; n >= 0 && bs.length < 10; n--) {
          const b = await rpc(inf.rpc_url, "eth_getBlockByNumber", [hexNum(n), false]);
          if (b) bs.push(b);
        }
        if (cancelled) return;
        setBlocks(bs);
        const addrs = Object.values(inf.contracts).filter(Boolean) as string[];
        let logs: ChainLog[] = [];
        try {
          logs = await rpc(inf.rpc_url, "eth_getLogs", [{ fromBlock: "0x0", toBlock: hexNum(latest), address: addrs }]);
        } catch {
          logs = await rpc(inf.rpc_url, "eth_getLogs", [{ fromBlock: "0x0", toBlock: hexNum(latest) }]);
        }
        const byTx = new Map<string, TxRow>();
        for (const log of logs) {
          const ev = decodeLog(log);
          if (!ev) continue;
          const key = String(log.transactionHash).toLowerCase();
          if (!byTx.has(key)) {
            byTx.set(key, {
              hash: log.transactionHash,
              block: parseInt(log.blockNumber, 16),
              txIndex: parseInt(log.transactionIndex, 16),
              events: [],
              receipt: null,
            });
          }
          byTx.get(key)!.events.push(ev);
        }
        const rows = [...byTx.values()].sort((a, b) => b.block - a.block || b.txIndex - a.txIndex);
        await Promise.all(rows.map(async (tx) => {
          try { tx.receipt = await rpc(inf.rpc_url, "eth_getTransactionReceipt", [tx.hash]); } catch { tx.receipt = null; }
        }));
        if (!cancelled) setTxs(rows);
      } catch (e) {
        if (!cancelled) setError("Không đọc được dữ liệu chain: " + errorMessage(e));
      }
    })();
    return () => { cancelled = true; };
  }, [txHash]);

  const latestBlock = blocks.length ? parseInt(blocks[0].number, 16) : null;

  return (
    <>
      <div className="header">
        <div>
          <div className="kicker">ThuốcThật · Tra cứu giao dịch</div>
          <h1>Chain mô phỏng cục bộ</h1>
          <div className="muted">Đọc trực tiếp từ RPC của Anvil: block, giao dịch, log <span className="mono">RootAnchored</span>, <span className="mono">DeviceRegistered</span>, <span className="mono">RecallPublished</span> đã giải mã theo ABI.</div>
        </div>
        <span className="badge green">Mạng blockchain mô phỏng cục bộ (chainId {info?.chain_id ?? "31337"})</span>
      </div>

      {error && <div className="errbox">{error}</div>}

      {txHash ? (
        <>
          <div><Link href="/chain">← Danh sách giao dịch</Link></div>
          <div className="card">
            <div className="card-head">
              <h2>Chi tiết giao dịch</h2>
              {detail && <span className={"badge " + (String(detail.receipt.status) === "0x1" ? "green" : "red")}>{String(detail.receipt.status) === "0x1" ? "Thành công" : "Thất bại"}</span>}
            </div>
            {!detail && <div className="empty">{detailMsg || "Đang đọc giao dịch từ RPC…"}</div>}
            {detail && (
              <div className="kv">
                <div><b>Tx hash:</b> <span className="mono">{txHash}</span></div>
                <div><b>Block:</b> {parseInt(detail.receipt.blockNumber, 16)} · <b>Thời gian:</b> {detail.block ? new Date(parseInt(detail.block.timestamp, 16) * 1000).toLocaleString("vi-VN") : "—"}</div>
                <div><b>Từ:</b> <span className="mono">{detail.receipt.from || ""}</span></div>
                <div><b>Đến:</b> <span className="mono">{detail.receipt.to || "(tạo hợp đồng)"}</span></div>
                <div><b>Gas dùng:</b> {parseInt(detail.receipt.gasUsed, 16).toLocaleString("vi-VN")} · <b>Số log:</b> {(detail.receipt.logs || []).length}</div>
              </div>
            )}
          </div>
          {detail && (
            <div className="card">
              <h2>Log sự kiện đã giải mã</h2>
              {detail.events.length ? detail.events.map((ev, i) => <EventDetail key={i} ev={ev} />) : <div className="empty">Giao dịch không có log sự kiện thuộc 3 hợp đồng.</div>}
            </div>
          )}
        </>
      ) : (
        <>
          <div className="chain-note">
            <b>Đây là mạng blockchain mô phỏng cục bộ (chainId {info?.chain_id ?? 31337})</b> — không phải mạng công khai.
            Dữ liệu block và giao dịch được đọc trực tiếp từ Anvil; không cần Etherscan.
            {info && <span className="mono"> · RPC {info.rpc_url} · chainId {info.chain_id ?? "—"}</span>}
          </div>

          <div className="card">
            <div className="card-head"><h2>Giao dịch của hợp đồng</h2><span className="badge">{txs.length} giao dịch</span></div>
            {!txs.length ? <div className="empty">{info ? "Chưa có giao dịch nào của hợp đồng." : "Đang đọc giao dịch từ RPC…"}</div> : (
              <div className="table-scroll">
                <table>
                  <thead><tr><th>Giao dịch</th><th>Block</th><th>Loại</th><th>Log đã giải mã</th><th>Trạng thái</th></tr></thead>
                  <tbody>
                    {txs.map((tx) => (
                      <tr key={tx.hash}>
                        <td><Link className="txlink" href={`/chain/tx/${tx.hash}`}>{short(tx.hash)}</Link></td>
                        <td>{tx.block}</td>
                        <td>{tx.events[0]?.type || "—"}</td>
                        <td>{tx.events.map((ev, i) => <div key={i}>{badgeFor(ev.type)} {eventSummary(ev)}</div>)}</td>
                        <td>{tx.receipt ? (String(tx.receipt.status) === "0x1" ? <span className="badge green">Thành công</span> : <span className="badge red">Thất bại</span>) : ""}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div className="card">
            <div className="card-head"><h2>Block mới nhất</h2><span className="badge gray">{blocks.length} block gần nhất{latestBlock !== null ? ` · #${latestBlock}` : ""}</span></div>
            <div className="table-scroll">
              <table>
                <thead><tr><th>Block</th><th>Hash</th><th>Thời gian</th><th>Số giao dịch</th><th>Gas dùng</th></tr></thead>
                <tbody>
                  {!blocks.length && <tr><td colSpan={5} className="empty">Chưa có block.</td></tr>}
                  {blocks.map((b) => (
                    <tr key={b.hash}>
                      <td><b>{parseInt(b.number, 16)}</b></td>
                      <td className="mono">{short(b.hash)}</td>
                      <td>{new Date(parseInt(b.timestamp, 16) * 1000).toLocaleString("vi-VN")}</td>
                      <td>{(b.transactions || []).length}</td>
                      <td>{parseInt(b.gasUsed, 16).toLocaleString("vi-VN")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </>
  );
}
