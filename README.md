# Data Oracle

Aplicacao local para conversar com bases de dados usando LLM.

O motor e agnostico de dominio: e-commerce e apenas uma base de demonstracao. A mesma descoberta semantica e o fallback local atendem bases financeiras, operacionais, industriais, de saude, RH, educacao, marketing, sensores e outros contextos.

## O que esta versao faz

- Aceita caminho para SQLite (`.db`, `.sqlite`, `.sqlite3`), CSV/TSV/TXT, Parquet, JSON/JSONL, Excel e pastas com esses arquivos, incluindo subpastas.
- Detecta automaticamente extensoes tabulares suportadas por Pandas, como Excel/ODS, Feather, ORC, Pickle, HTML, XML, Stata, SAS, SPSS e HDF.
- Extrai esquema, contagem aproximada e amostras sem enviar a base inteira ao LLM.
- Gera analise exploratoria local com perfil das colunas, qualidade de preenchimento, insights iniciais e sugestoes de perguntas para a base.
- Permite gerar o Mapa Inteligente sob demanda depois da conexão, combinando profiling tecnico, amostra representativa, interpretacao semantica por LLM e validacao das colunas sugeridas. Uma falha da IA não interrompe o acesso local à base.
- Em pastas com vários arquivos, mantém as tabelas válidas disponíveis e informa individualmente os arquivos vazios ou ilegíveis que foram ignorados.
- Sugere relacionamentos entre tabelas a partir de colunas de chave com o mesmo nome para orientar consultas com `JOIN`, sem unir automaticamente arquivos com estruturas diferentes.
- Exibe cards acionaveis com metricas, indicadores, perguntas, dashboards recomendados e alertas de qualidade; cada pergunta pode ser enviada para a conversa.
- Persiste localmente o ultimo caminho de base, provedor, modelo, URL do Ollama e limite de linhas. A chave OpenAI pode ser salva separadamente neste dispositivo pela interface.
- Gera SQL somente de leitura a partir de perguntas em linguagem natural.
- Executa a consulta com limite de linhas e mostra tabela, SQL e resposta em portugues.
- Suporta OpenAI Responses API ou Ollama local.
- Processa a base automaticamente depois da conexao e monta uma visao executiva unica.
- Detecta o dominio, entidades, medidas, dimensoes e campos temporais a partir do conteudo de cada base.
- Prioriza KPIs semanticamente recomendados pela LLM; sem IA, seleciona medidas numericas com heuristicas genericas que removem IDs, coordenadas e campos tecnicos.
- Calcula KPIs diretamente na fonte e cria graficos interativos com Plotly.
- Mantem contexto das ultimas mensagens para perguntas de acompanhamento no chat.
- Sugere e cria uma visualizacao para resultados tabulares do chat quando isso ajuda a resposta.
- Mantem esquema e SQL manual em uma area avancada, fora da jornada principal.
- Salva snapshots locais, permite favoritar indicadores e exporta relatorios HTML ou JSON.
- Conecta PostgreSQL e MySQL por URL SQLAlchemy, usando transacoes revertidas e consultas somente leitura.

## Como rodar

```powershell
python -m pip install -r requirements.txt
streamlit run app.py
```

Para OpenAI:

```powershell
$env:OPENAI_API_KEY="sua_chave"
streamlit run app.py
```

Como alternativa, informe a chave em **Opcoes avancadas** e clique em **Salvar neste dispositivo**. Ela sera carregada automaticamente nas proximas inicializacoes.

Para Ollama, deixe o servidor local rodando e selecione `Ollama` na barra lateral.

Para bancos remotos, abra **Opcoes avancadas** e informe uma URL como:

```text
postgresql://usuario:senha@host:5432/base
mysql+pymysql://usuario:senha@host:3306/base
```

## Observacoes de seguranca

- SQLite e aberto em modo somente leitura.
- Arquivos tabulares sao carregados em DuckDB em memoria.
- A aplicacao rejeita comandos que nao comecem com `SELECT` ou `WITH` e bloqueia palavras/operacoes destrutivas.
- A analise exploratoria usa amostras locais da base e nao precisa enviar dados ao LLM.
- O Mapa Inteligente envia apenas perfil tecnico e amostra representativa para a LLM, nunca a base inteira.
- O resultado do Mapa Inteligente e salvo localmente em `.data_oracle/discovery` por dataset_id para evitar reprocessamento desnecessario.
- As preferencias nao sensiveis sao salvas em `.data_oracle/settings.json`. Quando solicitado, a chave OpenAI e salva separadamente em `.data_oracle/secrets.json`, pasta ignorada pelo Git. Credenciais de bancos remotos continuam apenas na sessao.
- Analises e favoritos sao salvos localmente em `.data_oracle/workspace/`.
- Ainda assim, revise o SQL antes de usar em ambientes sensiveis ou antes de adicionar conectores para bancos transacionais.
