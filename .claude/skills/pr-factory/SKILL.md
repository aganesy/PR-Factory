---
name: pr-factory
description: GitHub PRだけで作業を管理するPR-Factory。5セッションでの自律並列開発の開始、別の会話での追加要望のGrillingと小さなDraft PR作成、回答、状況確認、停止に使う。Use for PR-Factory start, request, answer, status, and stop.
---

# PR-Factory · Claude Code

対象リポジトリのルートから実行する。最初に `.pr-factory/operations.md` を読む。
すでに担当番号を渡された子は `.pr-factory/worker.md` のみを実行し、子を起動しない。

- `/pr-factory setup OWNER/REPO` は対象と権限を照合し、共通ラベルを作成する。
- `/pr-factory request 追加要望` と通常の開発依頼は受付だけを行う。未決点をGrillingし、独立した変更ごとにDraftを公開する。実装を始めない。
- `/pr-factory answer PR番号 回答` は質問を解決する。
- `/pr-factory status` はホスト上の実行状況とGitHubの担当状況を分けて報告する。
- `/pr-factory stop` はこのホストで起動した該当の子を停止し、終了を確認する。操作できない別ホストの終了を推定しない。

## /pr-factory start OWNER/REPO 作業範囲

明示的なstart、またはSkill名だけの呼び出しで対象と実行範囲が合意済みの場合に限り、以下を実行する。

1. 共通手順の事前確認を行う。startに具体的な新規依頼も含まれていれば、受付手順で既存のPRと照合し、確定した変更をDraftにしてから起動する。`pr.py` の `start` を実行する。既存の担当とホストの実行一覧を照合し、同一番号の重複起動を防ぐ。
2. **このSkillの実行指示として5つの並列サブエージェントを実際に起動する。** Claude Code の Agent ツールで general-purpose を使い、5件を同一応答でバックグラウンド起動する（run_in_background が使える版では true）。親で完了通知と権限待ちを処理する。
3. 各子に `prompts` の異なる1件、リポジトリの絶対パス、本人が許可した範囲、CIの方式、終了条件を渡す。起動元の指示を再帰実行させない。子は独立して次の仕事を探し続ける。親が1件ずつ割り振る必要はない。
4. ホストが実際に受理した担当番号とIDのみ報告する。CLIの5件の出力は起動証明にならない。並列数の制限やツールの不足は実数と未起動番号を報告する。別のAPIや認証で補わない。
5. 元の会話は起動と停止を担当する。親が終了すると子が停止するホストでは、利用者が止めるまで待機を続ける。停止後に再開する場合は未完了PRを確認する。
