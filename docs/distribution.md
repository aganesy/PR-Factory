# PR-Factory の配布と検証

## 配布単位

[plugins/pr-factory](../plugins/pr-factory/) が両ホスト共通のプラグインです。Skillを単体で導入しても使えるように、実行に必要なファイルを [skills/pr-factory](../plugins/pr-factory/skills/pr-factory/) に収めています。参照先はインストール先から解決し、GitとGitHub CLIは開発対象の作業コピーで実行します。

| ファイル | 用途 |
| --- | --- |
| [plugin.json](../plugins/pr-factory/plugin.json) | 製品名、バージョン、配布者、紹介文、アイコンの定義元 |
| [.claude-plugin/marketplace.json](../.claude-plugin/marketplace.json) | Claude Code向けの配布カタログ |
| [.agents/plugins/marketplace.json](../.agents/plugins/marketplace.json) | Codex向けの配布カタログ |
| [skills.sh.json](../skills.sh.json) | Skills CLIで検索するディレクトリ |
| [SKILL.md](../plugins/pr-factory/skills/pr-factory/SKILL.md) | 起動、受付、状況確認、停止の共通入口 |
| [references](../plugins/pr-factory/skills/pr-factory/references/) | 必要なときに読み込む受付と作業の手順 |
| [scripts](../plugins/pr-factory/skills/pr-factory/scripts/) | GitHubの操作と、任意のプロジェクト指示の追加 |
| [commands](../plugins/pr-factory/commands/) | Claude Codeから短い名前で各操作を呼ぶための入口 |
| [examples](../examples/) | セットアップ用のGitHub Actions定義。ビルド時にSkillの `assets/` に同期する |

共通のSkillからClaude CodeのAgentとCodexのサブエージェントを使い分けます。起動時に子へ渡す作業手順とスクリプトの絶対パスは、インストール先のファイルから算出します。対象プロジェクトの同名ファイルは読み込みません。

## 直接導入

公開カタログを経由せずに両ホストのプロジェクトSkillとして配置する場合は、次の手順を使います。

```bash
git clone https://github.com/aganesy/PR-Factory.git
python3 PR-Factory/install.py /path/to/project --dry-run
python3 PR-Factory/install.py /path/to/project
```

Windowsでは `python3` を `py -3` に置き換えられます。インストーラーは `.agents/skills/pr-factory/` と `.claude/skills/pr-factory/` に必要なファイルをコピーします。`--no-route` を指定すると `AGENTS.md` と `CLAUDE.md` は変更しません。

導入先に同じ内容のファイルがあればそのまま使います。SkillのファイルやPR-Factoryの指示ブロックに差分がある場合は、どのファイルにも書き込まずに終了します。

## パッケージの生成と検証

Codexは共通の [plugin.json](../plugins/pr-factory/plugin.json) を読み込みます。[tools/package.py](../tools/package.py) はこの定義からClaude Code用のマニフェストと両ホストのカタログを生成します。Claude Code用のコマンドは同じスクリプトの `COMMANDS` で管理します。

```bash
python3 tools/package.py --sync
python3 tools/package.py
python3 -m unittest discover -s tests -v
claude plugin validate . --strict
claude plugin validate plugins/pr-factory --strict --profile directory
python3 tools/package.py --build
```

バージョン、参照先、アイコン、配布ファイルの整合性を確認し、固定順序と固定時刻で次のZIPを `dist/` に生成します。ビルドに必要なのはPythonの標準ライブラリのみです。

| ファイル | ZIPのルート |
| --- | --- |
| `pr-factory-portable-<version>.zip` | OpenAI向けの情報を含む共通の `plugin.json` と `skills/` |
| `pr-factory-claude-<version>.zip` | `.claude-plugin/plugin.json`、`commands/`、`skills/` |
| `pr-factory-skill-<version>.zip` | `SKILL.md`、`references/`、`scripts/`、`assets/` |

カタログ登録をローカルで確認するには、テスト用のプロファイルで以下を実行します。

```bash
claude plugin marketplace add .
claude plugin install pr-factory@aganesy
claude plugin details pr-factory@aganesy
codex plugin marketplace add .
codex plugin add pr-factory@aganesy
codex plugin list --marketplace aganesy --json
npx skills add . --list
```

## 配布範囲と権限

GitHubを配布元にするカタログです。各社の公式ディレクトリへの掲載には別途申請と審査があります。ビルドやテストは申請、外部公開、リリース作成を行いません。

プラグインに常駐サービス、認証情報、独自のテレメトリー、ホストの権限を広げるフックは含めません。GitHubへの投稿は対象リポジトリの公開範囲に従います。非公開情報や認証情報をPRに含めず、テストコマンドを実行する前に対象コードを確認してください。

## 配布仕様

- [Claude Code のマーケットプレイス](https://code.claude.com/docs/en/plugins/create-marketplace)
- [OpenAI のプラグイン構成とカタログ](https://developers.openai.com/plugins/build/plugins)
- [Agent Plugins のマニフェスト](https://agent-plugins.org/schemas/1.0.0/plugin.schema.json)
- [Skills CLI](https://github.com/vercel-labs/skills)

## PR-Factory本体の公開

配布する変更をまとめ、`plugins/pr-factory/plugin.json` の `version` を新しい `X.Y.Z` に上げます。`python3 tools/package.py --sync` で生成したカタログとマニフェストも同じコミットに含めます。[Release PR-Factory](../.github/workflows/release.yml) は `main` にバージョン変更が入ると起動します。同じ版の説明文変更だけでは公開しません。未公開の版は [Actions](https://github.com/aganesy/PR-Factory/actions/workflows/release.yml) の Run workflow で `main` を選んで実行できます。通常の開発PRでは本体の公開処理は行いません。

1. 読み取り権限のジョブで起動時のSHAを取得します。`python3 tools/test_all.py` で全自動テストと5並列×20巡の動作試験を実行します。テスト失敗、未実行、スキップ、想定失敗も公開を止めます。試験にはGit、Bash、jq、PyYAML、sha256sum、cmpが必要です。
2. 同じ作業ツリーからZIPを3種類生成してSHA256SUMSを付けます。書き込み権限のある公開ジョブは検証成功時だけ実行し、同じ実行の成果物とハッシュを照合します。既存タグの再利用、古い版への巻き戻し、検証中に進んだmainへの公開を防ぎます。
3. GitHub Releasesで `vX.Y.Z` と3種類のZIP、SHA256SUMSを公開してから `stable` を早送りで更新します。導入先のCI/CD構成は変更しません。既定ブランチから直接導入すると開発中の変更も入るため、検証済みの版が必要な場合はリリース成果物か `stable` を指定してください。

失敗時は実行ログと公開状況を確認します。公開前にmainが進んだ場合は最新のmainから手動で再実行します。公開済みのタグとファイルは上書きしません。公開後にstableの更新だけ失敗した場合はタグのSHAと配布物を確かめ、同じSHAまでstableを早送りしてください。

### ディレクトリ

- Anthropicはリポジトリ `aganesy/PR-Factory`、サブフォルダ `plugins/pr-factory`、追跡ブランチ `stable` を指定します。Pythonスクリプトを含むため、申請する組織のVerified資格を確認してください。
- OpenAIへの申請は `pr-factory-portable-X.Y.Z.zip` を使います。ローカル環境が必要で、MCPサーバーは含みません。公式ディレクトリの審査と更新は公開ワークフローとは別に行います。
- Skills CLIが参照するパスは `skills.sh.json` で定義しています。skills.shの検索結果への反映はサービス側の処理に依存します。
