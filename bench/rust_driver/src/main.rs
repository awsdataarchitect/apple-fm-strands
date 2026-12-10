//! One prompt in, one Strands Rust harness run out.
//!
//!   strands-rs-driver "<prompt>"        (the current directory is the task folder)
//!
//! Environment: OPENAI_BASE_URL and OPENAI_API_KEY are read by the SDK (the rig points them at the proxy on
//! 127.0.0.1:1977). RS_MCP_CONFIG, when set, is the path of an `mcpServers` JSON file.
//!
//! The settings match the Python harness runs in harness_suite.py: read, write, edit and shell only, no session,
//! no memory, no skills. The built-in `environment` plugin stays on, as it is in the other harnesses.
use std::env;

use strands::models::openai::{OpenAIApi, OpenAIModel};
use strands_harness::{create_harness, BuiltinToolName, HarnessAgentOptions};

#[tokio::main]
async fn main() -> strands::Result<()> {
    let prompt = env::args().nth(1).expect("usage: strands-rs-driver <prompt>");

    // RS_MAX_TOKENS is the reply limit the SDK sends as max_completion_tokens (default 600, the proxy's default cap).
    let max_tokens: u64 = env::var("RS_MAX_TOKENS").ok().and_then(|v| v.parse().ok()).unwrap_or(600);

    // RS_MODEL is the model id sent to fm serve: "system" (on-device, the default) or "pcc" (Private Cloud Compute).
    let model_id = env::var("RS_MODEL").unwrap_or_else(|_| "system".into());

    // The Responses API is the SDK's default; fm serve speaks Chat Completions.
    let model = OpenAIModel::builder()
        .api(OpenAIApi::Chat)
        .model_id(model_id.as_str())
        .max_tokens(max_tokens)
        .build()?;

    // RS_BUILTIN_TOOLS: comma-separated built-in tools; the default is the set every other harness run uses.
    let names = env::var("RS_BUILTIN_TOOLS").unwrap_or_else(|_| "read,write,edit,shell".into());
    let tools: Vec<BuiltinToolName> = names
        .split(',')
        .map(str::trim)
        .filter(|n| !n.is_empty())
        .map(|n| match n {
            "read" => BuiltinToolName::Read,
            "write" => BuiltinToolName::Write,
            "edit" => BuiltinToolName::Edit,
            "shell" => BuiltinToolName::Shell,
            other => panic!("RS_BUILTIN_TOOLS: unknown tool {other}"),
        })
        .collect();

    let options = match env::var("RS_MCP_CONFIG") {
        Ok(path) => HarnessAgentOptions::builder()
            .model(model)
            .builtin_tools(tools.clone())
            .session(false)
            .memory(false)
            .skills(false)
            .mcp_servers(path.as_str())
            .build(),
        Err(_) => HarnessAgentOptions::builder()
            .model(model)
            .builtin_tools(tools)
            .session(false)
            .memory(false)
            .skills(false)
            .build(),
    };

    let mut agent = create_harness(options).await?;
    let result = agent.invoke(prompt.as_str()).await?;
    println!("\n--- final ---\n{result}");
    agent.shutdown().await
}
