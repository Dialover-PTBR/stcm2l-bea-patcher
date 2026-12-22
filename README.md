# stcm2l-bea-patcher (MIT)

Ferramenta open-source em Python para aplicar arquivos de localização comunitária em
contêineres `CPK` (`STCM2L`), `BEA` (`BIN_`, `Lua`, `BFLYT`, `BNTX`) e fontes `BFFNT`,
operando **exclusivamente** sobre arquivos locais extraídos da cópia própria do usuário.

> **Aviso legal:** este repositório contém **apenas código-fonte (licença MIT)** e a fonte
> livre *Manufacturing Consent* (SIL OFL 1.1). Ele **não** contém arquivos proprietários,
> chaves de criptografia, ferramentas de descriptografia, textos originais ou imagens da obra.

## Requisitos

- Python 3.10 ou superior
- Dependência única: `pip install -r requirements.txt` (`zstandard`)
- Pasta `romfs/` extraída legalmente da sua própria cópia
- Dados públicos de localização em [`Dialover-PTBR/traducao-dlge-ptb`](https://github.com/Dialover-PTBR/traducao-dlge-ptb)

## Uso rápido

```bash
git clone https://github.com/Dialover-PTBR/stcm2l-bea-patcher.git
git clone https://github.com/Dialover-PTBR/traducao-dlge-ptb.git

cd stcm2l-bea-patcher
pip install -r requirements.txt

python -m tools.release.build_patch \
  --romfs /caminho/para/seu/romfs \
  --traducao ../traducao-dlge-ptb \
  --out ./saida_patch
```

Veja instruções completas de instalação e contribuição em [docs/05-guia-instalacao-beta.md](docs/05-guia-instalacao-beta.md).
