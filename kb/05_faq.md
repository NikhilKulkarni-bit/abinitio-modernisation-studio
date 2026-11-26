# FAQ

## Is any customer code executed during analysis?
No. Files are parsed as text. Scripts, graphs and plans are never run.

## Where does the knowledge base come from?
Curated migration articles plus articles generated from the conversion library itself (component and function mappings), so the KB
always matches what the converter actually does. A link to the dedicated enterprise knowledge base (e.g. Confluence) is configurable.

## Does the assistant use an LLM?
By default it answers offline from the analysis and the knowledge base. If OPENAI_API_KEY or AZURE_OPENAI_* settings are configured,
the same retrieved facts are phrased by the LLM; it is instructed to answer only from that context.

## Which Spark versions are supported?
Generated code targets Spark 3.3+ (tested on 3.5). Databricks Runtime 12.2 LTS or newer; Glue 4.0 or newer; EMR 6.10 or newer.
