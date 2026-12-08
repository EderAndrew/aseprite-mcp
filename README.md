# Aseprite MCP

Servidor local que conecta assistentes de IA compatíveis com o Model Context Protocol (MCP) ao Aseprite. Pelo chat, o assistente pode inspecionar arquivos `.aseprite`, visualizar frames e propor retoques em regiões específicas de um sprite.

## Por que o projeto existe

O projeto surgiu da vontade de usar IA como apoio no processo de criação de pixel art. O assistente ajuda a inspecionar o sprite, experimentar um retoque localizado e comparar o resultado com o original. O artista conduz o desenho, decide quais sugestões aproveitar e pode retocar manualmente a cópia aprovada no Aseprite.

## O que já funciona

| Ação | Ferramentas | Resultado |
| --- | --- | --- |
| Verificar a integração | `aseprite_doctor` | Confirma que o Aseprite executa Lua e informa as versões do editor e da API. |
| Consultar o contexto artístico | `get_art_context` | Lê referências, tamanho do canvas, paleta e regras visuais do projeto. |
| Inspecionar um sprite | `get_sprite_info` | Lê as dimensões, o modo de cor, a contagem de frames, o tamanho da primeira paleta e a estrutura de camadas. |
| Inspecionar a timeline | `get_sprite_timeline` | Lista os frames, suas durações e as tags de animação. |
| Visualizar um frame | `get_sprite_preview` | Retorna um PNG das camadas visíveis, preservando a transparência e com ampliação opcional. |
| Inspecionar o editor aberto | `get_editor_capture` | Lê o frame publicado pelo artista, com as mudanças ainda em memória. |
| Editar uma região | `apply_pixel_patch` | Aplica os pixels indicados em uma camada e um frame e salva uma cópia editável. |
| Revisar uma proposta | `propose_pixel_patch`, `preview_pixel_patch`, `accept_pixel_patch`, `reject_pixel_patch` | Gera o antes e o depois para o artista decidir se quer salvar uma cópia ou descartar a proposta. |

## Arquitetura e tecnologias

```text
Cliente MCP ← stdio → servidor Python → Aseprite em modo batch (scripts Lua)
```

- **Python 3.10+ e SDK oficial do MCP.** O [server.py](server.py) registra as ferramentas, valida os caminhos e os parâmetros recebidos, gerencia as propostas temporárias e devolve dados e imagens ao cliente pelo transporte local `stdio`.
- **Aseprite em modo batch.** O [aseprite.py](aseprite.py) localiza o executável e inicia o Aseprite como subprocesso para executar os scripts. O fluxo trabalha com arquivos salvos no disco e pode ser usado com a janela do editor fechada.
- **Lua e API de scripts do Aseprite.** Os scripts executam as operações no formato nativo do editor. [doctor.lua](doctor.lua) verifica o ambiente, [sprite_info.lua](sprite_info.lua) lê os metadados, [sprite_timeline.lua](sprite_timeline.lua) lê a timeline, [sprite_preview.lua](sprite_preview.lua) renderiza os frames e [pixel_patch.lua](pixel_patch.lua) aplica as edições.
- **uv.** Instala as dependências declaradas em [pyproject.toml](pyproject.toml) nas versões registradas em [uv.lock](uv.lock).

## Rodar localmente

Com Python 3.10 ou mais recente, [uv](https://docs.astral.sh/uv/) e [Aseprite](https://www.aseprite.org/) instalados, rode na pasta deste MCP.

```sh
uv sync --locked
uv run --locked python server.py
```

O servidor fica aguardando requisições MCP pela entrada padrão. Configure o cliente com o caminho absoluto do Python criado em `.venv` e passe o caminho absoluto de `server.py` como argumento. Se o Aseprite estiver fora do PATH ou das pastas padrão do macOS, configure `ASEPRITE_PATH` com o caminho do executável.

Depois de cadastrar o servidor, chame `aseprite_doctor` pelo cliente MCP para verificar a conexão com o Aseprite.

## Inspecionar um sprite salvo

No cadastro do MCP, configure `ASEPRITE_ASSETS_ROOT` com o caminho absoluto da pasta que você autoriza inspecionar. Abra um chat local e peça ao Codex para chamar `get_sprite_info`, usando um caminho relativo à pasta configurada, como `Magos.aseprite`.

A ferramenta lê o canvas, o modo de cor, a quantidade de frames, o tamanho da primeira paleta e as camadas. As camadas seguem a ordem da API do Aseprite, de baixo para cima dentro de cada grupo, com `depth` começando em zero. O script usa a versão salva no disco e não chama comandos de gravação.

## Inspecionar a timeline

Chame `get_sprite_timeline` com o caminho de um arquivo `.aseprite` relativo a `ASEPRITE_ASSETS_ROOT`. A ferramenta lê a versão salva no disco e devolve os frames em ordem, cada um com sua duração em milissegundos. Use o número do frame em `get_sprite_preview` para ver a imagem correspondente.

Cada tag inclui nome, primeiro e último frame (inclusive), direção (`forward`, `reverse`, `ping_pong` ou `ping_pong_reverse`) e o valor de repetições salvo no Aseprite. O valor `0` indica a configuração padrão de repetição do editor. A duração total soma cada frame uma vez, independentemente das tags e suas repetições. Sprites sem tags retornam uma lista vazia.

## Visualizar um frame

`get_sprite_preview` devolve um PNG com as camadas visíveis do frame solicitado e preserva o canal alfa. Passe o caminho relativo à pasta autorizada. O frame padrão é `1` e a escala padrão é `1`, que corresponde ao tamanho original. Use um fator inteiro de `1` a `16` para ampliar por vizinho mais próximo, com limite de 2048 pixels por lado.

No chat, peça para chamar `get_sprite_preview` com `path="Magos.aseprite"`, `frame=1` e `scale=4`. O [sprite_preview.lua](sprite_preview.lua) renderiza a imagem, e o servidor envia o PNG como um bloco de imagem MCP.

## Contexto artístico por projeto

Crie `aseprite-art-context.json` na raiz configurada em `ASEPRITE_ASSETS_ROOT`.
Chame `get_art_context` antes de propor um sprite ou retoque. Use as referências
retornadas com `get_sprite_preview` para avaliar a linguagem visual.

O perfil tem `version: 1`, `project`, uma lista `references` com `path` relativo
a essa raiz, `frame` a partir de 1 e `role`, e um objeto `style`. Em `style`,
informe `scope`, `canvas_width`, `canvas_height`, `transparent_background`,
`palette` com grupos de cores `#RRGGBB` e `rules` com as orientações de desenho.
Use o escopo para indicar a quais peças o perfil se aplica.

## Capturar o documento aberto no Aseprite

Compacte `package.json`, `capture.lua` e `chat.lua` da pasta [aseprite-extension](aseprite-extension/)
na raiz de um arquivo ZIP com a extensão `.aseprite-extension`. Abra o pacote no Aseprite
ou instale-o pelas preferências, em **Extensions → Add Extension**.

Com o documento aberto, escolha **File → Scripts → MCP: Capture Active Document**. A extensão
captura as camadas visíveis do frame ativo direto da memória, inclusive os retoques ainda sem
salvar. Use `get_editor_capture` para receber o PNG, a camada ativa, o número do frame, a duração,
a indicação de mudanças pendentes e o horário da captura. Repita o comando no editor para atualizar
a prévia depois de editar ou trocar de documento.

A captura local `mcp-editor-capture.snapshot` é substituída a cada publicação. Ela fica na pasta
de configuração do Aseprite. No macOS padrão o MCP encontra essa pasta automaticamente. Para outro
local, configure `ASEPRITE_EDITOR_CAPTURE` com o caminho absoluto desse arquivo. O comando no
editor autoriza a leitura da prévia capturada, inclusive para um documento aberto fora de
`ASEPRITE_ASSETS_ROOT`. O editor mantém o documento e o arquivo original intactos. A captura
tem limite de 2048 pixels por lado. O fluxo foi testado no macOS.

## Chat do Artista no Aseprite

Instale o pacote atualizado da extensão e use o Codex CLI autenticado. Em um
terminal aberto na pasta deste projeto, inicie o serviço local:

```sh
uv sync --locked
ASEPRITE_ASSETS_ROOT="/caminho/para/assets" uv run --locked python artist_chat.py
```

Abra **File → Scripts → MCP: Chat do Artista**, cole o código mostrado no terminal
e clique em **Conectar**. Escreva uma pergunta e clique em **Enviar**. Para uma
análise visual, marque **Enviar frame ativo e vizinhos salvos ao Codex**. A captura
inclui mudanças sem salvar, com até 512 pixels por lado. Se o documento salvo
estiver dentro da pasta autorizada, o chat consulta a timeline e os dois vizinhos
pelo MCP. O histórico curto dura enquanto a conexão com o painel estiver ativa.

Em **Analisar**, peça observações ou sugestões de texto. Em **Criar na camada vazia**,
selecione uma camada visível e desbloqueada, vazia no frame ativo de um sprite RGB.
Peça um desenho e clique em **Enviar**. A criação tem até 32 × 32 pixels, é
centralizada no canvas e entra como uma única ação de **Desfazer**. Se o documento
ou a seleção mudar enquanto o Codex trabalha, o painel mostra a prévia e deixa
você escolher onde aplicar. Depois de revisar, use o salvamento normal do editor.

## Editar pixels em uma cópia

`apply_pixel_patch` recebe o sprite, um novo caminho de saída, o frame, a camada, um retângulo autorizado e uma lista de pixels. Os caminhos são relativos a `ASEPRITE_ASSETS_ROOT`. Os frames e as camadas começam em 1. Conte as camadas na ordem de `get_sprite_info`, incluindo os grupos. As coordenadas do canvas começam em 0, e as cores usam `#RRGGBBAA`.

O [pixel_patch.lua](pixel_patch.lua) altera apenas os pixels listados dentro do retângulo e da cel existente. A ferramenta aceita sprites RGB com cel desvinculada em camada de imagem comum e desbloqueada. O destino deve estar numa pasta existente em um sistema de arquivos com suporte a hard links. Para revisar a cópia pelo chat, chame `get_sprite_preview` com o caminho de saída.

## Revisar uma proposta de edição

1. Chame `propose_pixel_patch` com os mesmos argumentos de `apply_pixel_patch`, omitindo `output`. O retorno inclui o ID da proposta, o frame, a camada, a região e a contagem de pixels alterados.
2. Chame `preview_pixel_patch` com o ID e, por exemplo, `scale=4`. O MCP envia dois PNGs do mesmo frame, antes e depois, com as camadas visíveis. As imagens usam os arquivos temporários capturados na criação da proposta.
3. Depois de revisar, chame `accept_pixel_patch` com o ID e um caminho novo, como `Magos-revisado.aseprite`. Abra a cópia no Aseprite para retocá-la. Para descartar a proposta, chame `reject_pixel_patch` com o ID.

As propostas ficam disponíveis enquanto o mesmo processo MCP estiver ativo. A aprovação compara o SHA-256 da versão salva no disco com o da versão usada na proposta e recusa a operação se o original mudou. Salve eventuais retoques no Aseprite antes de aprovar para que essa verificação possa detectá-los. Se houver conflito, crie uma proposta a partir da versão atual. A aprovação grava apenas um arquivo novo. A rejeição descarta as cópias temporárias.

## Testes

Rode a suíte de testes na pasta do MCP.

```sh
uv run --locked python -m unittest -v
```

## Estado do projeto

O Aseprite MCP está em desenvolvimento. A versão atual cobre inspeção de sprites e timelines, prévia de frames e revisão de edições localizadas. Os próximos passos incluem validar o ciclo de trabalho com retoques manuais no Aseprite e ampliar o suporte a animações, paletas, camadas e tilesets.

## Créditos

Desenvolvido por [nativcode.com.br](https://nativcode.com.br).
