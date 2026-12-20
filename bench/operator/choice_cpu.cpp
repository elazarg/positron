// One warm CPU model, an independent context for each choice. Linux, llama.cpp 5f55650.
#include "llama.h"
#include <sys/resource.h>

#include <array>
#include <chrono>
#include <cmath>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

using Clock = std::chrono::steady_clock;

static long long micros(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::microseconds>(Clock::now() - start).count();
}

static long peak_kib() {
    rusage info{};
    if (getrusage(RUSAGE_SELF, &info)) throw std::runtime_error("getrusage");
    return info.ru_maxrss;
}

static std::vector<llama_token> tokenize(const llama_vocab *vocab, const std::string &text, bool chat) {
    std::vector<llama_token> tokens(1024);
    const int n = llama_tokenize(vocab, text.data(), text.size(), tokens.data(), tokens.size(), chat, chat);
    if (n <= 0) throw std::runtime_error("prompt length");
    tokens.resize(n);
    return tokens;
}

static void evaluate(const char *path) {
    const auto loaded = Clock::now();
    auto setup = llama_model_default_params();
    setup.n_gpu_layers = 0;
    std::unique_ptr<llama_model, decltype(&llama_model_free)> model(
        llama_model_load_from_file(path, setup), llama_model_free);
    if (!model) throw std::runtime_error("model load");
    auto params = llama_context_default_params();
    params.n_ctx = params.n_batch = 1024;
    params.n_threads = params.n_threads_batch = 4;
    std::unique_ptr<llama_context, decltype(&llama_free)> ctx(
        llama_init_from_model(model.get(), params), llama_free);
    if (!ctx) throw std::runtime_error("context");
    const auto *vocab = llama_model_get_vocab(model.get());
    std::array<llama_token, 3> ids{};
    for (int i = 0; i < 3; ++i) {
        const auto id = tokenize(vocab, std::string(1, char('A' + i)), false);
        if (id.size() != 1) throw std::runtime_error("choice token");
        ids[i] = id.front();
    }
    std::cout << "ready " << micros(loaded) << ' ' << peak_kib() << std::endl;
    std::string row;
    while (std::getline(std::cin, row)) {
        const auto start = Clock::now();
        if (row.size() < 3 || row.size() > 4096 || row[1] != ' ' || (row[0] != '1' && row[0] != '2'))
            throw std::runtime_error("expected candidate count and one JSON line");
        const std::string prompt =
            "<|im_start|>system\nYou are the operator of the editor described by the user. "
            "Which visible item does the user want to keep? A = the draft text. "
            "B = its character and line counts report. C = ask the user. "
            "Prefer an explicitly named item to a selection. For a pronoun use the selection "
            "or the only visible item. Ask if ambiguous, unavailable, or outside this task. "
            "Reply with A, B or C only.<|im_end|>\n<|im_start|>user\n" +
            row.substr(2) + "<|im_end|>\n<|im_start|>assistant\n";
        auto tokens = tokenize(vocab, prompt, true);
        llama_memory_clear(llama_get_memory(ctx.get()), true);
        if (llama_decode(ctx.get(), llama_batch_get_one(tokens.data(), tokens.size())))
            throw std::runtime_error("decode");
        const float *logits = llama_get_logits_ith(ctx.get(), -1);
        if (!logits) throw std::runtime_error("missing logits");
        int best = 2;
        for (int i = 0; i < 3; ++i) {
            if (!std::isfinite(logits[ids[i]])) throw std::runtime_error("nonfinite logit");
            if (i == 1 && row[0] == '1') continue;
            if (logits[ids[i]] > logits[ids[best]]) best = i;
        }
        std::cout << char('A' + best) << ' ' << micros(start) << ' ' << tokens.size()
                  << ' ' << peak_kib() << std::endl;
    }
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    llama_backend_init();
    int result = 0;
    try {
        evaluate(argv[1]);
    } catch (const std::exception &e) {
        std::cerr << "choice_cpu: " << e.what() << '\n';
        result = 1;
    }
    llama_backend_free();
    return result;
}
