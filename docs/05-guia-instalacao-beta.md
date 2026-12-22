# Guia de Instalação e Compilação — Beta Comunitária PT-BR

Este guia explica como gerar e instalar o mod de tradução de fã em **português do Brasil** para **DIABOLIK LOVERS GRAND EDITION** (Nintendo Switch, Title ID `0100BD700E648000`, versão `v0`), usando **exclusivamente** a sua própria cópia legal do jogo.

> **Aviso legal:** este projeto é uma tradução de fã não oficial e sem fins lucrativos. Nenhum arquivo do jogo (`.nsp`, `.xci`, `romfs/`, `exefs/`), chave de criptografia (`prod.keys`) ou texto/imagem original protegido por direitos autorais é distribuído nos repositórios públicos.

---

## 1. O que está incluído nesta Beta (M4.6)

- **100% do texto traduzido para PT-BR** (`136.156` entradas):
  - *DIABOLIK LOVERS Haunted dark Bridal* (todas as rotas, finais, After Story e Heaven)
  - *DIABOLIK LOVERS More,Blood* (todas as rotas, finais, After Story e Heaven)
  - Menus, escolhas do sistema, Backlog, nomes de ambientes e títulos de OST em romaji oficial
- **Fonte nativa com acentuação completa do PT-BR** (`á, é, í, ó, ú, â, ê, ô, ã, õ, ç, à, ü, …`)
- **Localização gráfica (HUD, menus e galeria):** 389 texturas localizadas em 20 arquivos `.bea` + 11 títulos de música em romaji no Sound Gallery do *Haunted dark Bridal* (`ve_sp_sound.lyt`).
- **Status de revisão:** esta é uma **beta comunitária** — 100% do texto está traduzido e jogável, mas a revisão humana linha a linha faz parte do marco **M5 (Release 1.0)**.

---

## 2. Pré-requisitos

1. **Sua própria cópia legal** de *DIABOLIK LOVERS GRAND EDITION* (Nintendo Switch, Title ID `0100BD700E648000`, `v0`) com a pasta `romfs/` já extraída:
   - No **Nintendo Switch desbloqueado**: extraia o `romfs` do seu cartucho/eShop usando ferramentas como `nxdumptool`.
   - No **Ryujinx**: clique com o botão direito no jogo → *Extract Data* → *RomFS*.
   - A pasta `romfs/` extraída deve conter `script.cpk` e a subpasta `Archive/` (incluindo `Archive/font.nxonnx32.bea`).
2. **Python 3.10 ou superior** instalado no computador.
3. Os dois repositórios públicos da organização **Dialover-PTBR**:
   - [`Dialover-PTBR/stcm2l-bea-patcher`](https://github.com/Dialover-PTBR/stcm2l-bea-patcher) (código do construtor, licença MIT)
   - [`Dialover-PTBR/traducao-dlge-ptb`](https://github.com/Dialover-PTBR/traducao-dlge-ptb) (arquivos CSV da tradução sem texto-fonte, recortes mínimos `erase_patches` e fonte *Manufacturing Consent* SIL OFL 1.1)

---

## 3. Gerando o Mod LayeredFS (passo a passo)

1. Instale a única dependência Python (`zstandard`) dentro da pasta do `patcher`:

```bash
pip install -r requirements.txt
```

2. Execute o construtor apontando para o seu `romfs/`, para a pasta `traducao/` e para a pasta de saída desejada:

```bash
python -m tools.release.build_patch \
  --romfs "/caminho/para/seu/romfs" \
  --traducao "../traducao-dlge-ptb" \
  --out "./patch_ptbr"
```

3. O processo leva cerca de 3 a 5 minutos (ele valida os hashes SHA-256 dos CSVs, injeta os acentos PT-BR na sua fonte original, gera todas as 389 texturas localizadas e reempacota o mod). Ao final, será criada a estrutura pronta:

```text
patch_ptbr/
└── atmosphere/
    └── contents/
        └── 0100BD700E648000/
            └── romfs/
                ├── script.cpk
                └── Archive/
                    ├── font.nxonnx32.bea
                    ├── lua.nxonnx32.bea
                    └── ...
```

---

## 4. Como instalar

### No Nintendo Switch (Atmosphère / LayeredFS)
1. Copie a pasta `atmosphere/` gerada dentro de `patch_ptbr/` para a **raiz do cartão SD** do Switch (mesclando com a pasta `atmosphere/` existente).
2. Inicie o jogo normalmente — o Atmosphère aplicará a tradução automaticamente via LayeredFS.

### No Ryujinx
1. Clique com o botão direito em **DIABOLIK LOVERS GRAND EDITION** na lista de jogos → **Open Mods Directory**.
2. Crie uma pasta chamada `ptbr-beta` (ou o nome que preferir) dentro do diretório de mods.
3. Copie a pasta `romfs/` (de dentro de `patch_ptbr/atmosphere/contents/0100BD700E648000/romfs/`) para dentro de `ptbr-beta/romfs/`.
4. Clique com o botão direito no jogo → **Manage Mods** → confirme que `ptbr-beta` está marcado e inicie o jogo.

---

## 5. Como reportar erros ou contribuir com revisões

Encontrou algum erro de digitação, gênero trocado, texto saindo da caixa ou sugestão de melhoria?

- **Reportar um problema:** abra uma *Issue* em [`Dialover-PTBR/traducao-dlge-ptb`](https://github.com/Dialover-PTBR/traducao-dlge-ptb) informando:
  1. Jogo (*Haunted dark Bridal* ou *More,Blood*), personagem e capítulo/arco (ex.: `Ayato — Dark 04`);
  2. Um print da tela ou o trecho exato da fala com problema;
  3. A sugestão de correção.
- **Enviar correção via Pull Request:**
  - Os textos em `traducao-dlge-ptb/text/` são arquivos **CSV UTF-8 (sem BOM)** com exatamente 3 colunas: `id,source_hash,target` (1 entrada por linha, com quebras de linha escritas como `\n` literal).
  - **Importante:** edite os CSVs em um editor de texto/código (como VS Code, Notepad++ ou diretamente no GitHub) — **evite abrir e salvar pelo Excel**, pois ele pode adicionar BOM ou alterar fórmulas (`-`, `+`, `=`).
  - Todo Pull Request passa automaticamente pelo validador de CI (`validate_pr.py`), que garante integridade de `id`, `source_hash`, códigos de controle e limites da caixa de texto.
