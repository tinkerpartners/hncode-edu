## Ý tưởng

Sắp xếp mảng $A$ tăng dần. Với mỗi đoạn liên tiếp $[i, i+k)$, chi phí là
$\displaystyle C(i) = \sum_{j=i}^{i+k-1} |a_j - b|$. Khi dịch cửa sổ sang phải một ô,
chỉ cần bớt phần tử rời khỏi cửa sổ và cộng phần tử mới vào:

$$
C(i+1) = C(i) - |a_i - b| + |a_{i+k} - b|
$$

```svg
<svg viewBox="0 0 520 130" width="520" height="130" font-family="Arial, sans-serif" font-size="14">
  <title>Cửa sổ k = 3 trượt trên mảng đã sắp xếp; l và r là hai con trỏ</title>
  <g fill="#fff" stroke="#52606d">
    <rect x="20" y="40" width="60" height="40"/><rect x="100" y="40" width="60" height="40"/>
    <rect x="180" y="40" width="60" height="40" fill="#fff4e0"/><rect x="260" y="40" width="60" height="40" fill="#fff4e0"/>
    <rect x="340" y="40" width="60" height="40" fill="#fff4e0"/><rect x="420" y="40" width="60" height="40"/>
  </g>
  <g text-anchor="middle" fill="#1f2933">
    <text x="50" y="66">1</text><text x="130" y="66">2</text><text x="210" y="66">4</text>
    <text x="290" y="66">8</text><text x="370" y="66">9</text><text x="450" y="66">11</text>
  </g>
  <rect x="176" y="36" width="228" height="48" rx="6" fill="none" stroke="#f08c00" stroke-width="3"/>
  <g fill="#1971c2" text-anchor="middle">
    <text x="210" y="112">l</text><text x="370" y="112">r</text>
    <text x="290" y="24">chi phí 3 + 1 + 2 = 6</text>
  </g>
</svg>
```

Đáp án là $\min_i C(i)$; độ phức tạp $O(n \log n)$ do sắp xếp, phần trượt cửa sổ là $O(n)$.

## Code mẫu

```cpp
#include <bits/stdc++.h>
using namespace std;

int main() {
    int n, k; long long b;
    cin >> n >> k >> b;
    vector<long long> a(n);
    for (auto &x : a) cin >> x;
    sort(a.begin(), a.end());
    if (k == 0) { cout << 0 << '\n'; return 0; }
    long long cost = 0;
    for (int j = 0; j < k; ++j) cost += llabs(a[j] - b);
    long long best = cost;
    for (int j = k; j < n; ++j) {
        cost += llabs(a[j] - b) - llabs(a[j - k] - b);
        best = min(best, cost);
    }
    cout << best << '\n';
}
```

## Minh họa tương tác

```widget
tram-k-nhom
```
