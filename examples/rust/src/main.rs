use strands::models::openai::{OpenAIApi, OpenAIModel};
use strands_harness::{create_harness, HarnessAgentOptions};

#[tokio::main]
async fn main() -> strands::Result<()> {
    // fm serve has no Responses API, which is the SDK's default, so ask for Chat Completions.
    // OPENAI_BASE_URL and OPENAI_API_KEY are read from the environment.
    let model = OpenAIModel::builder()
        .api(OpenAIApi::Chat)
        .model_id("system")
        .build()?;

    let mut agent = create_harness(HarnessAgentOptions::builder().model(model).build()).await?;
    agent.invoke("Read note.txt and tell me what it says").await?;
    agent.shutdown().await
}
