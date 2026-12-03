// egprof.hpp - adds up where the time goes (Lyrelight's own; for measuring only). Built with -DEG_PROFILE, the program
// prints the table at its end when EG_PROF is set; otherwise the timers are nothing at all.
#ifndef EG_PROF_HPP
#define EG_PROF_HPP
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <map>
#include <mutex>
#include <string>
#include <vector>

#ifdef EG_PROFILE
namespace egprof
{
struct Table
{
    std::mutex lock;
    std::map<std::string, std::pair<double, long>> ms;
    ~Table()
    {
        if (!std::getenv("EG_PROF"))
            return;
        std::vector<std::pair<double, std::string>> rows;
        for (auto &kv : ms)
            rows.push_back({kv.second.first, kv.first});
        std::sort(rows.rbegin(), rows.rend());
        for (auto &r : rows)
            std::fprintf(stderr, "P %9.1f ms %6ld x  %s\n", r.first, ms[r.second].second, r.second.c_str());
    }
};
inline Table &table()
{
    static Table t;
    return t;
}
struct Scope
{
    const char *name;
    std::chrono::steady_clock::time_point t0 = std::chrono::steady_clock::now();
    explicit Scope(const char *n) : name(n) {}
    ~Scope()
    {
        double d = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
        std::lock_guard<std::mutex> g(table().lock);
        auto &e = table().ms[name];
        e.first += d;
        e.second += 1;
    }
};
struct Marks // m("what") adds the time since the last mark (or since this was made) under "what"
{
    std::chrono::steady_clock::time_point t = std::chrono::steady_clock::now();
    void operator()(const char *name)
    {
        auto n = std::chrono::steady_clock::now();
        double d = std::chrono::duration<double, std::milli>(n - t).count();
        t = n;
        std::lock_guard<std::mutex> g(table().lock);
        auto &e = table().ms[name];
        e.first += d;
        e.second += 1;
    }
};
} // namespace egprof
#define EG_CAT2(a, b) a##b
#define EG_CAT(a, b) EG_CAT2(a, b)
#define EGT(name) egprof::Scope EG_CAT(eg_scope_, __LINE__)(name)
#else
namespace egprof
{
struct Marks
{
    void operator()(const char *) {}
};
} // namespace egprof
#define EGT(name) ((void)0)
#endif
#endif
