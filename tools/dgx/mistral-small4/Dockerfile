FROM dgx-mistral-small4:20261107

# This vLLM build imports the pre-5.17 Pixtral rotary-embedding API.
# Keep the compatibility pin private to Mistral; Qwen's base image is untouched.
RUN python3 -m pip install --no-cache-dir 'transformers==5.16.1'
RUN python3 -c "import transformers; assert transformers.__version__ == '5.16.1'; import vllm.model_executor.models.pixtral; import vllm.model_executor.models.mistral3"
