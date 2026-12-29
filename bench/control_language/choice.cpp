// Feed only public synthetic cases to a warm CPU model. Score one A/B token.
// The same pinned llama.cpp and Qwen as bench/operator/choice_cpu.cpp.
#include "llama.h"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <iomanip>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <sys/resource.h>
#include <vector>

using Clock = std::chrono::steady_clock;
using Tokens = std::vector<llama_token>;

static long long micros(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::microseconds>(Clock::now() - start).count();
}

static long peak_kib() {
    rusage info{};
    if (getrusage(RUSAGE_SELF, &info)) throw std::runtime_error("getrusage");
    return info.ru_maxrss;
}

static Tokens tokenize(const llama_vocab *vocab, const std::string &text, bool prompt = true) {
    Tokens tokens(1024);
    const int n = llama_tokenize(vocab, text.data(), text.size(), tokens.data(), tokens.size(),
                                 prompt, prompt);
    if (n <= 0) throw std::runtime_error("prompt length");
    tokens.resize(n);
    return tokens;
}

static llama_token label(const llama_vocab *vocab, const char *letter) {
    auto ids = tokenize(vocab, letter, false);
    if (ids.size() != 1) throw std::runtime_error("expected one token per choice");
    return ids[0];
}

// One line per case. The two parts are split only at the supplied boundary.
// Expand newlines after splitting. Cases contain no arbitrary payloads.
static std::string expand(std::string text) {
    std::replace(text.begin(), text.end(), '\r', '\n');
    return text;
}

static void evaluate() {
    const auto start = Clock::now();
    auto setup = llama_model_default_params();
    setup.n_gpu_layers = 0;
    std::unique_ptr<llama_model, decltype(&llama_model_free)> model(
        llama_model_load_from_file("/qwen.gguf", setup), llama_model_free);
    if (!model) throw std::runtime_error("model load");
    auto params = llama_context_default_params();
    params.n_ctx = params.n_batch = 1024;
    params.n_threads = params.n_threads_batch = 4;
    std::unique_ptr<llama_context, decltype(&llama_free)> ctx(
        llama_init_from_model(model.get(), params), llama_free);
    if (!ctx) throw std::runtime_error("context");
    const auto *vocab = llama_model_get_vocab(model.get());
    const auto a = label(vocab, "A"), b = label(vocab, "B");
    auto memory = llama_get_memory(ctx.get());
    std::cout << "ready " << micros(start) << ' ' << peak_kib() << std::endl;
    std::cout << std::setprecision(9);
    std::string row;
    Tokens previous;
    while (std::getline(std::cin, row)) {
        const auto began = Clock::now();
        auto split = row.find('\t');
        if (row.size() > 4096 || split == std::string::npos || split < 2 ||
            (row[0] != 'F' && row[0] != 'S' && row[0] != 'C'))
            throw std::runtime_error("expected mode and two prompt parts");
        auto prefix = expand(row.substr(1, split - 1));
        auto fixed = tokenize(vocab, prefix);
        auto tokens = tokenize(vocab, prefix + expand(row.substr(split + 1)));
        if (fixed.size() >= tokens.size() ||
            !std::equal(fixed.begin(), fixed.end(), tokens.begin()))
            throw std::runtime_error("token split changed the prompt");
        const bool cache = row[0] == 'C';
        const int reused = cache && previous == fixed ? int(fixed.size()) : 0;
        if (reused) {
            // Remove the entire previous user record, even if it starts the same.
            if (!llama_memory_seq_rm(memory, 0, reused, -1) ||
                llama_memory_seq_pos_max(memory, 0) != reused - 1)
                throw std::runtime_error("prefix trim failed");
        } else {
            llama_memory_clear(memory, true);
        }
        // A fresh split uses the same batch shapes as reuse. This separates
        // numerical differences due to batching from previous case history.
        const int split_at = row[0] == 'F' ? 0 : int(fixed.size());
        if (split_at && !reused &&
            llama_decode(ctx.get(), llama_batch_get_one(tokens.data(), split_at)))
            throw std::runtime_error("prefix decode");
        auto batch = llama_batch_get_one(tokens.data() + split_at, tokens.size() - split_at);
        if (llama_decode(ctx.get(), batch)) throw std::runtime_error("decode");
        const float *logits = llama_get_logits_ith(ctx.get(), -1);
        if (!logits || !std::isfinite(logits[a]) || !std::isfinite(logits[b]) ||
            llama_memory_seq_pos_max(memory, 0) + 1 != int(tokens.size()))
            throw std::runtime_error("invalid choice or context");
        const auto elapsed = micros(began);
        std::cout << logits[a] << ' ' << logits[b] << ' ' << elapsed << ' ' << tokens.size()
                  << ' ' << fixed.size() << ' ' << reused << ' ' << peak_kib() << std::endl;
        if (cache)
            previous = std::move(fixed);
        else
            previous.clear();
    }
}

int main() {
    llama_backend_init();
    int result = 0;
    try {
        evaluate();
    } catch (const std::exception &e) {
        std::cerr << "control language: " << e.what() << '\n';
        result = 1;
    }
    llama_backend_free();
    return result;
}
