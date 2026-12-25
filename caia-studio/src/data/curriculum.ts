import type { Chapter } from '../types'

// ============================================================================
// CAIA Level 1 Curriculum — 7 topics, broken into lectures with key terms,
// formulas and a chapter-end quiz. Content is educational and exam-aligned.
// Weights are approximate shares of a 300-hour plan and are adjustable.
// ============================================================================

export const CURRICULUM: Chapter[] = [
  // --------------------------------------------------------------------------
  // CHAPTER 1 — INTRODUCTION TO ALTERNATIVE INVESTMENTS
  // --------------------------------------------------------------------------
  {
    id: 'intro',
    index: 1,
    title: 'Introduction to Alternative Investments',
    subtitle: 'Foundations: what alts are, the environment, and the math you need',
    weight: 12,
    accent: '#6366f1',
    lectures: [
      {
        id: 'l1',
        title: 'What Is an Alternative Investment?',
        summary: 'Define alternatives, their characteristics, and why they exist.',
        estMinutes: 35,
        content: [
          'An **alternative investment** is anything other than long-only, publicly traded investments in stocks, bonds, and cash. The category is defined as much by *strategy* as by *asset*: hedge funds and private equity are "alternatives" even though they may hold traditional securities, because of how they are managed.',
          'Alternatives typically share several characteristics: **active management** in less-efficient markets, **narrow manager specialization**, **illiquidity**, **higher yields** than comparable public assets, and **limited historical data** that makes standard benchmarking hard. They often use **leverage**, **short positions**, and **derivatives**.',
          'Common categories include hedge funds, private equity and private debt, real assets (real estate, infrastructure, commodities, natural resources), structured products, digital assets, and funds of funds. The unifying idea is that they behave differently from traditional 60/40 portfolios and can improve **diversification**.',
        ],
        keyTerms: [
          { term: 'Alternative investment', definition: 'Any investment other than long-only public equities, fixed income, and cash; includes both niche assets and active strategies.' },
          { term: 'Illiquidity', definition: 'The inability to buy or sell quickly without a material price concession; common in private and real assets.' },
          { term: 'Active management', definition: 'A strategy that seeks to outperform a benchmark through security selection or market timing rather than passive tracking.' },
          { term: 'Diversification', definition: 'Combining assets whose returns are not perfectly correlated to reduce portfolio risk for a given level of return.' },
        ],
        examTips: [
          'CAIA defines alternatives by strategy AND asset class — remember hedge funds hold traditional securities but are still "alts".',
          'Know the shared traits: illiquidity, specialization, leverage/shorting, limited data.',
        ],
      },
      {
        id: 'l2',
        title: 'The Environment of Alternative Investments',
        summary: 'Players, regulation, and the structure of the alternatives industry.',
        estMinutes: 30,
        content: [
          'The alternatives ecosystem includes **asset owners** (pensions, endowments, sovereign wealth funds, family offices), **fund managers / GPs** (general partners who run the strategy), **LPs** (limited partners who provide capital), **fund of funds**, **primaries / secondaries**, and **service providers** (administrators, custodians, auditors, consultants).',
          'Governance and regulation differ sharply by strategy. Hedge funds are **lightly regulated** and mostly open to accredited/qualified investors; private funds rely on exemptions (e.g., the U.S. private placement rules). Post-crisis rules such as registration and reporting requirements increased transparency without eliminating the private nature of these markets.',
          'A key structural feature is the **investment lifecycle**: commitment → capital call → investment → value creation → exit → distributions. Understanding who does what — and the **principal–agent** dynamics between LPs and GPs — is central to the exam.',
        ],
        keyTerms: [
          { term: 'General Partner (GP)', definition: 'The fund manager who makes investment decisions and has unlimited liability for the partnership.' },
          { term: 'Limited Partner (LP)', definition: 'A passive investor who contributes capital and has liability limited to that contribution.' },
          { term: 'Capital call', definition: 'A demand by the GP for LPs to fund part of their committed capital as deals are sourced.' },
          { term: 'Accredited investor', definition: 'An investor meeting income/net-worth thresholds permitted to access private/less-regulated offerings.' },
        ],
        examTips: [
          'Distinguish GP (decision-maker) vs LP (capital provider) and their liability differences.',
          'Know the lifecycle: commitment → call → invest → exit → distribute.',
        ],
      },
      {
        id: 'l3',
        title: 'Quantitative Foundations',
        summary: 'The arithmetic and algebra you need: returns, compounding, log returns.',
        estMinutes: 45,
        content: [
          '**Holding-period return** is (P₁ − P₀ + D) / P₀. For multi-period, use the **geometric mean** of (1+r) factors minus 1, not the simple average, because compounding matters. The **money-weighted return** (IRR) weights by cash flows; the **time-weighted return** (TWR) removes the effect of external cash flows and is the fair measure of manager skill.',
          '**Continuously compounded (log) returns** are r = ln(P₁/P₀). Logs are additive across time (r_tot = r₁ + r₂) and across assets, which simplifies modeling. Convert between simple and log: ln(1+R) ≈ r for small returns.',
          'You should be comfortable with **discounting**, **NPV/IRR**, and **annualization**: multiply a periodic return by the number of periods per year for simple annualization, but annualize volatility by √time under the random-walk assumption.',
        ],
        keyTerms: [
          { term: 'Time-weighted return (TWR)', definition: 'Geometric linking of sub-period returns that removes the impact of cash flows; measures manager performance.' },
          { term: 'Money-weighted return (IRR)', definition: 'The discount rate equating the PV of outflows to inflows; sensitive to the timing/size of cash flows.' },
          { term: 'Log return', definition: 'Continuously compounded return ln(P₁/P₀); additive over time and across assets.' },
          { term: 'Geometric mean', definition: 'The compound-average return; always ≤ arithmetic mean and the correct multi-period average.' },
        ],
        formulas: [
          { label: 'Holding-period return', expr: 'R = (P₁ − P₀ + D) / P₀' },
          { label: 'Log return', expr: 'r = ln(P₁ / P₀)' },
          { label: 'Geometric mean', expr: 'R_g = (∏(1 + rᵢ))^(1/n) − 1' },
        ],
        examTips: [
          'TWR is for manager skill; IRR is for the investor’s actual cash-flow experience.',
          'Log returns add; simple returns do not.',
        ],
      },
      {
        id: 'l4',
        title: 'Statistical Foundations',
        summary: 'Mean, variance, covariance, distributions, and hypothesis testing.',
        estMinutes: 50,
        content: [
          'Risk and return start with **mean (expected return)** and **variance / standard deviation**. **Covariance** and **correlation** describe how two assets move together; correlation is covariance divided by the product of standard deviations and lies in [−1, 1]. **Skewness** measures asymmetry; **kurtosis** measures fat tails. Alternatives often show negative skew and fat tails — rare but severe losses.',
          'Many traditional models assume **normal distributions**, but alternative returns are often **non-normal** (leptokurtic). This makes standard deviation a poor sole risk measure and motivates **drawdown**, **VaR**, and **CVaR**.',
          '**Hypothesis testing**: state H₀ and H₁, pick a significance level (α, often 5%), compute a test statistic, and reject H₀ if the p-value < α. A **t-test** compares a mean to a benchmark; **Type I error** rejects a true null, **Type II** fails to reject a false null. For benchmarking manager alpha, the question is usually "is alpha statistically different from zero?"',
        ],
        keyTerms: [
          { term: 'Correlation', definition: 'Standardized covariance in [−1,1] measuring the direction and strength of co-movement.' },
          { term: 'Skewness', definition: 'Third-moment measure of distribution asymmetry; alternatives often exhibit negative skew.' },
          { term: 'Kurtosis', definition: 'Fourth-moment measure of tail thickness; fat tails imply more extreme outcomes than a normal.' },
          { term: 'p-value', definition: 'Probability of observing the result (or more extreme) if H₀ is true; smaller means stronger evidence against H₀.' },
          { term: 'Type I / II error', definition: 'Type I = rejecting a true null; Type II = failing to reject a false null.' },
        ],
        formulas: [
          { label: 'Variance', expr: 'σ² = E[(X − μ)²]' },
          { label: 'Correlation', expr: 'ρ = Cov(X,Y) / (σ_X · σ_Y)' },
        ],
        examTips: [
          'Negative skew + fat tails → standard deviation understates tail risk.',
          'Alpha ≠ 0 only if statistically significant (p < significance level).',
        ],
      },
      {
        id: 'l5',
        title: 'Financial Economics Foundations',
        summary: 'CAPM, efficient markets, arbitrage, and risk-neutral valuation ideas.',
        estMinutes: 45,
        content: [
          'The **Capital Asset Pricing Model (CAPM)** says expected return = risk-free rate + β × (market risk premium), where β is sensitivity to the market. **Alpha** is return unexplained by beta — the portion a skilled manager adds. **Sharpe ratio** = (return − rf) / total risk; **Treynor** uses beta.',
          '**Efficient Market Hypothesis** comes in weak, semi-strong, and strong forms. Alternatives thrive where markets are *less* efficient and information is *private* (e.g., private company valuations), so active management can earn persistent alpha — but with higher idiosyncratic risk and fees.',
          '**Arbitrage** is riskless profit from price discrepancies; **no-arbitrage** is the foundation of derivatives pricing. **Risk-neutral valuation** prices a derivative as the discounted expected payoff under a probability measure where all assets earn the risk-free rate — a computational device, not a belief about real-world probabilities.',
        ],
        keyTerms: [
          { term: 'Alpha', definition: 'Excess return relative to what beta predicts; a measure of manager value-add.' },
          { term: 'Beta', definition: 'Sensitivity of an asset’s return to the market portfolio return.' },
          { term: 'Sharpe ratio', definition: '(Portfolio return − risk-free rate) / portfolio standard deviation.' },
          { term: 'Arbitrage', definition: 'A riskless, self-financing trade that locks in a profit from mispricing.' },
          { term: 'Risk-neutral measure', definition: 'A hypothetical probability under which all assets grow at the risk-free rate; used to price derivatives.' },
        ],
        formulas: [
          { label: 'CAPM expected return', expr: 'E(Rᵢ) = R_f + βᵢ (E(R_m) − R_f)' },
          { label: 'Sharpe ratio', expr: 'S = (R_p − R_f) / σ_p' },
        ],
        examTips: [
          'Sharpe uses total risk; Treynor uses systematic (beta) risk.',
          'Risk-neutral valuation is a pricing tool, not a real-world forecast.',
        ],
      },
      {
        id: 'l6',
        title: 'Measures of Risk and Performance',
        summary: 'Drawdown, VaR, CVaR, Sharpe/Sortino, and benchmarking alternatives.',
        estMinutes: 45,
        content: [
          '**Drawdown** is the peak-to-trough decline; **Maximum Drawdown (MDD)** is the worst such decline over a period — a key pain/survival metric for illiquid and leveraged strategies. **Value at Risk (VaR)** states the loss not exceeded at a given confidence over a horizon (e.g., 95% 1-day VaR = −2%). VaR ignores what happens beyond the threshold.',
          '**Conditional VaR (CVaR / Expected Shortfall)** is the *average* loss in the worst (1−confidence) tail — it captures tail severity that VaR misses and is coherent. **Sortino ratio** is like Sharpe but penalizes only downside deviation.',
          'Because alternatives are illiquid, **appraisal (smoothed) returns** understate volatility and autocorrelation; **de-smoothing** and **illiquidity-adjusted** risk measures matter. Benchmarks are often custom or peer-based because no single market index fits.',
        ],
        keyTerms: [
          { term: 'Maximum Drawdown', definition: 'The largest peak-to-trough percentage decline in value over a period.' },
          { term: 'Value at Risk (VaR)', definition: 'The loss threshold not expected to be exceeded at a given confidence level over a horizon.' },
          { term: 'Conditional VaR (CVaR)', definition: 'The expected loss conditional on exceeding the VaR threshold; a tail-average measure.' },
          { term: 'Sortino ratio', definition: 'Risk-adjusted return using downside deviation instead of total volatility.' },
          { term: 'Appraisal smoothing', definition: 'Infrequent marking that artificially reduces measured volatility of illiquid assets.' },
        ],
        formulas: [
          { label: 'Sortino ratio', expr: 'Sortino = (R_p − R_f) / downside deviation' },
        ],
        examTips: [
          'CVaR > VaR in magnitude and is coherent; VaR alone hides tail severity.',
          'Smoothed/illiquid returns understate true risk — beware low vol on private assets.',
        ],
      },
      {
        id: 'l7',
        title: 'Derivatives and Risk-Neutral Valuation',
        summary: 'Forwards, futures, options, and pricing by no-arbitrage.',
        estMinutes: 45,
        content: [
          'A **forward** is a custom OTC contract to buy/sell an asset at a set price on a date; a **futures** contract is the exchange-traded, marked-to-market version. The **no-arbitrage forward price** is F = S·e^((r−q)T) where q is the dividend/lease yield — it must equal the cost of carrying the asset.',
          'An **option** gives the right (not obligation) to transact. **Put–call parity** links European prices: C − P = S − K·e^(−rT). **Swap** agreements exchange cash-flow streams (e.g., fixed for floating).',
          'Risk-neutral valuation: price a derivative as the present value of its expected payoff under the risk-neutral measure, discounting at the risk-free rate. The **binomial** model builds a replicating portfolio of stock + cash to price an option step by step; the **Black–Scholes** formula is its continuous-time limit.',
        ],
        keyTerms: [
          { term: 'Forward price (no-arbitrage)', definition: 'F = S·e^((r−q)T); the carry-cost relationship that prevents arbitrage.' },
          { term: 'Put–call parity', definition: 'C − P = S − K·e^(−rT) for European options; ties call, put, stock, and bond prices.' },
          { term: 'Risk-neutral valuation', definition: 'Pricing as discounted expected payoff under the risk-neutral measure at r_f.' },
          { term: 'Replicating portfolio', definition: 'A combination of underlying + cash that mimics a derivative’s payoff, used to price it.' },
        ],
        formulas: [
          { label: 'Forward price', expr: 'F = S · e^((r−q)T)' },
          { label: 'Put–call parity', expr: 'C − P = S − K·e^(−rT)' },
        ],
        examTips: [
          'Futures are marked-to-market daily; forwards settle at maturity.',
          'No-arbitrage: the derivative price equals the cost of its replicating portfolio.',
        ],
      },
    ],
    quiz: [
      { id: 'q1', question: 'Which best defines an "alternative investment" per CAIA?', options: ['Only commodities and real estate', 'Anything other than long-only public stocks, bonds, and cash', 'Any asset with a credit rating below investment grade', 'Only hedge funds and private equity'], correct: 1, explanation: 'Alternatives are defined broadly as anything other than long-only publicly traded stocks, bonds, and cash — including both niche assets and active strategies like HF/PE.' },
      { id: 'q2', question: 'Which return measure removes the effect of external cash flows to isolate manager skill?', options: ['Money-weighted return', 'Time-weighted return', 'Arithmetic mean', 'Internal rate of return'], correct: 1, explanation: 'TWR geometrically links sub-period returns to remove cash-flow timing effects; IRR/MWR is sensitive to cash flows.' },
      { id: 'q3', question: 'Log (continuously compounded) returns are useful because they are:', options: ['Always positive', 'Additive over time', 'Equal to simple returns', 'Symmetric by definition'], correct: 1, explanation: 'Log returns add across time and across assets, which simplifies modeling, unlike simple returns.' },
      { id: 'q4', question: 'A strategy with negative skew and fat tails implies:', options: ['Lower risk than a normal distribution', 'More frequent extreme losses than a normal', 'No diversifiable risk', 'Perfect correlation with the market'], correct: 1, explanation: 'Negative skew and fat tails (leptokurtosis) mean more and worse extreme outcomes than a normal — standard deviation understates tail risk.' },
      { id: 'q5', question: 'Conditional VaR (CVaR) differs from VaR in that it:', options: ['Ignores the tail', 'Averages losses beyond the VaR threshold', 'Uses only the best case', 'Equals the maximum drawdown'], correct: 1, explanation: 'CVaR (Expected Shortfall) is the average loss in the worst tail beyond VaR, capturing severity VaR hides.' },
      { id: 'q6', question: 'Put–call parity for European options states:', options: ['C + P = S + K', 'C − P = S − K·e^(−rT)', 'C = P + S', 'C·P = S·K'], correct: 1, explanation: 'C − P = S − K·e^(−rT) ties call, put, stock, and discounted strike together under no-arbitrage.' },
      { id: 'q7', question: 'Appraisal smoothing in illiquid assets tends to:', options: ['Overstate volatility', 'Understate measured volatility', 'Eliminate drawdowns', 'Increase correlation to equities'], correct: 1, explanation: 'Infrequent marking smooths returns and understates true volatility and autocorrelation.' },
    ],
  },

  // --------------------------------------------------------------------------
  // CHAPTER 2 — REAL ASSETS
  // --------------------------------------------------------------------------
  {
    id: 'realassets',
    index: 2,
    title: 'Real Assets',
    subtitle: 'Real estate, infrastructure, commodities, natural resources, and tangibles',
    weight: 18,
    accent: '#10b981',
    lectures: [
      {
        id: 'l1',
        title: 'Overview of Real Estate',
        summary: 'Property types, the role of real estate, and its return drivers.',
        estMinutes: 40,
        content: [
          '**Real estate** is a core real asset providing **income (yield)** plus **capital appreciation** and an **inflation hedge**. Return drivers: rental income, occupancy, lease structures, location, interest rates, and supply/demand cycles. It is **inefficient, heterogeneous, and local**.',
          'Property sectors include **core** (stabilized, low-leverage, income-focused), **core-plus**, **value-add** (renovate/reposition), and **opportunistic** (development, higher risk/return). Investment vehicles range from **direct ownership** and **REITs** (listed real estate trusts) to **commingled funds** and **debt**.',
          'Real estate is **illiquid** with high transaction costs and is typically **appraised** rather than marked daily, producing smoothed returns. It offers diversification and inflation sensitivity but carries **lease/tenant risk**, **vacancy**, and **capital expenditure** needs.',
        ],
        keyTerms: [
          { term: 'REIT', definition: 'A listed or private Real Estate Investment Trust that owns/manages income property and typically distributes most income.' },
          { term: 'Core vs opportunistic', definition: 'Core = stabilized, low-risk income; opportunistic = development/higher-risk, higher-return strategies.' },
          { term: 'Cap rate', definition: 'Net operating income divided by property value; the unlevered yield on a property.' },
          { term: 'Appraisal smoothing', definition: 'Infrequent valuation that understates real estate volatility.' },
        ],
        formulas: [
          { label: 'Capitalization rate', expr: 'Cap rate = NOI / Property Value' },
          { label: 'Net Operating Income', expr: 'NOI = Rent − Operating Expenses' },
        ],
        examTips: [
          'Cap rate is the unlevered yield; lower cap rate = higher price/lower yield.',
          'Real estate is an inflation hedge but illiquid and locally inefficient.',
        ],
      },
      {
        id: 'l2',
        title: 'Real Estate Assets & Valuation Methods',
        summary: 'Income, cost, and sales-comparison approaches; leverage effects.',
        estMinutes: 45,
        content: [
          'Three valuation approaches: **income approach** (capitalize NOI or discount projected cash flows — DCF), **cost approach** (replacement cost minus depreciation), and **sales comparison** (recent comparable transactions). The income approach dominates for institutional property.',
          '**Leverage amplifies returns**: with mortgage financing, equity return = (property return − cost of debt) × leverage factor, so modest property gains become large equity gains (and losses). **REIT valuation** adds the effects of the capital markets, NAV discounts/premiums, and dividend yield.',
          'Key metrics: **Funds From Operations (FFO)** = net income + depreciation − gains on sales; **Adjusted FFO (AFFO)** subtracts recurring capex and straight-lining to approximate true cash flow. **Debt service coverage (DSCR)** and **loan-to-value (LTV)** gauge leverage safety.',
        ],
        keyTerms: [
          { term: 'Funds From Operations (FFO)', definition: 'NOI proxy for REITs: net income + depreciation − property sale gains.' },
          { term: 'Adjusted FFO (AFFO)', definition: 'FFO less recurring capex and straight-line rent; closer to sustainable cash flow.' },
          { term: 'Discounted Cash Flow (DCF)', definition: 'Valuation by discounting projected future cash flows to present value.' },
          { term: 'Loan-to-Value (LTV)', definition: 'Loan amount divided by property value; a leverage/risk gauge.' },
        ],
        formulas: [
          { label: 'FFO', expr: 'FFO = Net Income + Depreciation − Gain on Sales' },
          { label: 'Equity return with leverage', expr: 'r_e ≈ (r_p − r_d) × (Asset/Equity) + r_d' },
        ],
        examTips: [
          'AFFO is the better cash-flow measure than FFO (it removes non-cash and capex).',
          'Leverage multiplies both upside and downside equity returns.',
        ],
      },
      {
        id: 'l3',
        title: 'Commodities',
        summary: 'Spot vs futures, roll yield, contango/backwardation, and the collateral yield.',
        estMinutes: 40,
        content: [
          'A **commodity** is a raw material (energy, metals, agriculture). Investors usually access via **futures**, not physical. Total return on a commodity futures position = **spot price change + roll yield + collateral (cash) yield**.',
          '**Roll yield** arises from the futures curve. In **backwardation** (spot > futures), rolling a long position forward earns a positive roll; in **contango** (futures > spot), rolling loses money. Most broad indices have historically benefited from backwardation in some markets.',
          'Commodities are a classic **inflation hedge** and **diversifier** (low correlation to equities) but are **unproductive** (no cash flow) and **volatile**. They are also exposed to **weather, geopolitics, and USD** moves. **Storage/convolution (Theory of Storage)** explains the curve via carrying costs and convenience yield.',
        ],
        keyTerms: [
          { term: 'Roll yield', definition: 'Gain/loss from rolling a futures position as it approaches expiry; driven by the curve shape.' },
          { term: 'Contango', definition: 'Futures price above spot; rolling long loses money.' },
          { term: 'Backwardation', definition: 'Spot price above futures; rolling long earns a positive roll.' },
          { term: 'Convenience yield', definition: 'The non-monetary benefit of physically holding a commodity; lowers futures price.' },
        ],
        formulas: [
          { label: 'Total commodity return', expr: 'Return = ΔSpot + Roll Yield + Collateral Yield' },
        ],
        examTips: [
          'Commodities have NO intrinsic cash flow — return comes from price, roll, and collateral.',
          'Backwardation is friendly to longs; contango hurts longs.',
        ],
      },
      {
        id: 'l4',
        title: 'Natural Resources and Land',
        summary: 'Farmland, timberland, and raw land as investable real assets.',
        estMinutes: 35,
        content: [
          '**Farmland** generates income from crop leases or crop-share arrangements and benefits from food demand and, sometimes, land appreciation. It offers inflation linkage and low correlation to financial assets.',
          '**Timberland** returns come from **biological growth** (trees grow regardless of price — "the biological clock"), **timber price changes**, and **land value**. Managers can **flex harvest timing** (store the crop on the stump) to sell into strong markets — a real option absent in most assets.',
          '**Raw land / infrastructure-adjacent land** is a longer-horizon play on development, resources, or strategic use. All natural-resource investments carry **climate, regulatory, and commodity-price** risk and are highly **illiquid**.',
        ],
        keyTerms: [
          { term: 'Timberland', definition: 'Managed forests providing returns from growth, price, and land; harvest timing is a real option.' },
          { term: 'Crop-share lease', definition: 'A farmland lease where rent is paid as a share of the crop output.' },
          { term: 'Real option (harvest timing)', definition: 'The flexibility to delay harvesting timber to sell into better price environments.' },
        ],
        examTips: [
          'Timber’s unique feature: biological growth is independent of market price.',
          'Natural resources diversify but are illiquid and climate-exposed.',
        ],
      },
      {
        id: 'l5',
        title: 'Infrastructure',
        summary: 'Core, mature, and greenfield infrastructure; concessions and regulation.',
        estMinutes: 40,
        content: [
          '**Infrastructure** are capital-intensive, long-lived assets providing essential services (transport, utilities, energy, telecom, social). They are intended for public use and often have **natural monopolies** with **regulated returns**.',
          'Categories: **core** (operating, low risk, stable cash flows), **core-plus / mature** (some merit), and **greenfield** (construction, higher risk). Assets are accessed via **PPP/concessions**, **regulated utilities**, or **merchant** exposures.',
          'Return drivers: availability/usage fees, **inflation-indexed** tariffs, and concession length. Risks: **construction**, **regulatory/political**, **demand**, and **refinancing**. Infrastructure offers steady yield and inflation linkage but is **illiquid** and often **leveraged**.',
        ],
        keyTerms: [
          { term: 'Greenfield', definition: 'Newly built infrastructure still under construction; highest risk/return.' },
          { term: 'Concession', definition: 'A long-term right to operate an asset and collect revenues under a contract.' },
          { term: 'Merchant infrastructure', definition: 'Assets exposed to market prices/demand rather than fixed regulated tariffs.' },
          { term: 'Natural monopoly', definition: 'A market where one provider is most efficient (e.g., a water network), inviting regulation.' },
        ],
        examTips: [
          'Core infrastructure ≈ bond-like yield + inflation linkage; greenfield ≈ equity-like risk.',
          'Regulatory and political risk are the defining infrastructure risks.',
        ],
      },
      {
        id: 'l6',
        title: 'Other Real Assets & Tangible Assets',
        summary: 'Art, wine, collectibles, and intangibles as alternative real assets.',
        estMinutes: 30,
        content: [
          '**Tangible collectibles** (art, wine, classic cars, rare coins, memorabilia) are **unproductive** (no yield) and valued by scarcity, provenance, and taste. Returns are **idiosyncratic**, liquidity is **very low**, and **authentication/storage** costs are material.',
          '**Intangibles** (patents, royalties, litigation finance, music/brand rights) generate contractual cash flows and are increasingly packaged as investments. **Royalty/income streams** from IP can provide inflation-linked yield.',
          'These assets **diversify** traditional portfolios and may hedge inflation, but the exam emphasizes their **high idiosyncratic risk, illiquidity, and lack of standardized pricing** versus the income-producing real assets above.',
        ],
        keyTerms: [
          { term: 'Tangible asset', definition: 'A physical collectible (art, wine, etc.) with value from scarcity and provenance; no cash flow.' },
          { term: 'Intangible asset', definition: 'Non-physical rights (patents, royalties) that can generate contractual cash flows.' },
          { term: 'Provenance', definition: 'Documented history/ownership of a collectible; central to its value and authenticity.' },
        ],
        examTips: [
          'Tangibles produce no income — total return is purely price appreciation.',
          'Liquidity and authentication are the dominant risks for collectibles.',
        ],
      },
    ],
    quiz: [
      { id: 'q1', question: 'A "core" real estate strategy is best described as:', options: ['High-leverage development', 'Stabilized, low-leverage, income-focused', 'Short-term flipping', 'Only raw land'], correct: 1, explanation: 'Core = stabilized, low-risk, income-focused properties with little leverage; opportunistic/development is the high-risk end.' },
      { id: 'q2', question: 'Cap rate is defined as:', options: ['NOI / Property Value', 'Property Value / NOI', 'Rent / NOI', 'LTV / NOI'], correct: 0, explanation: 'Cap rate = Net Operating Income divided by Property Value, the unlevered yield.' },
      { id: 'q3', question: 'In a contango futures curve, a long commodity roll position experiences:', options: ['Positive roll yield', 'Negative roll yield', 'Zero roll yield', 'No exposure to spot'], correct: 1, explanation: 'Contango (futures > spot) means rolling a long loses money — negative roll yield.' },
      { id: 'q4', question: 'The unique feature of timberland versus most assets is:', options: ['It pays a dividend', 'Biological growth independent of price', 'It is highly liquid', 'It has no land value'], correct: 1, explanation: 'Trees grow regardless of market price; managers can time harvests (a real option).' },
      { id: 'q5', question: 'Which infrastructure type carries the highest risk/return?', options: ['Core', 'Greenfield', 'Regulated utility', 'Availability-based PPP'], correct: 1, explanation: 'Greenfield (under construction) is the highest-risk, highest-return infrastructure.' },
      { id: 'q6', question: 'A key risk of tangible collectibles is:', options: ['High and stable yield', 'Very low liquidity and idiosyncratic pricing', 'Low correlation to inflation', 'Regulated returns'], correct: 1, explanation: 'Collectibles are very illiquid with idiosyncratic, non-standardized pricing and no cash flow.' },
      { id: 'q7', question: 'Adjusted FFO (AFFO) improves on FFO by:', options: ['Adding back gains on sales', 'Subtracting recurring capex and straight-lining', 'Ignoring depreciation', 'Using gross revenue'], correct: 1, explanation: 'AFFO subtracts recurring capital expenditures and straight-line rent to better reflect sustainable cash flow.' },
    ],
  },

  // --------------------------------------------------------------------------
  // CHAPTER 3 — HEDGE FUNDS
  // --------------------------------------------------------------------------
  {
    id: 'hedgefunds',
    index: 3,
    title: 'Hedge Funds',
    subtitle: 'Strategies, structures, fees, and how each style makes (and risks) money',
    weight: 18,
    accent: '#f59e0b',
    lectures: [
      {
        id: 'l1',
        title: 'The Hedge Fund Industry',
        summary: 'Structure, fees, liquidity terms, and the LP–GP relationship.',
        estMinutes: 40,
        content: [
          'Hedge funds are **private, lightly regulated** pooled vehicles pursuing **absolute return** via leverage, shorting, and derivatives across asset classes. They are accessed mainly by **accredited/qualified** investors through **limited partnerships** (GP manages, LP invests).',
          'The dominant fee model is **"2 and 20"**: a ~2% **management fee** on assets and a ~20% **performance/incentive fee** on gains, often with a **high-water mark** (no incentive fee until prior losses recovered) and sometimes a **hurdle rate**.',
          'Liquidity is governed by **lock-ups**, **notice periods**, and **redemption gates**. Because returns are **appraised/smoothed** and strategies are opaque, **operational due diligence** (custody, admin, audit) is as important as investment due diligence.',
        ],
        keyTerms: [
          { term: 'Absolute return', definition: 'A goal of positive returns in all markets, versus benchmarking to a directional index.' },
          { term: 'High-water mark', definition: 'A mechanism ensuring incentive fees are paid only on gains above the fund’s prior peak NAV.' },
          { term: 'Lock-up', definition: 'A period during which investors cannot redeem their capital.' },
          { term: '2 and 20', definition: 'The classic hedge fund fee: ~2% management fee + ~20% performance fee.' },
        ],
        examTips: [
          'High-water mark protects LPs from paying twice on the same gains.',
          'Hedge funds are absolute-return, multi-asset, and use leverage/shorting/derivatives.',
        ],
      },
      {
        id: 'l2',
        title: 'Equity Hedge Funds',
        summary: 'Long/short equity, market-neutral, and fundamental vs quantitative.',
        estMinutes: 40,
        content: [
          '**Equity hedge** funds take **long and short** positions in public equities, using bottom-up or top-down, fundamental or quantitative approaches. Net exposure can range from market-neutral (~0 net) to biased long/short.',
          '**Market-neutral (statistical arbitrage)** seeks to eliminate market beta, profiting from relative mispricings; returns depend on stock-selection skill, not market direction. **Long/short** keeps a net long tilt to capture some market beta plus alpha.',
          'Risks: **factor exposure** (value/growth, size), **crowding** (many funds in the same names), **short squeezes**, and **liquidity** in the shorts. Performance is often measured versus a long-only benchmark plus an absolute target.',
        ],
        keyTerms: [
          { term: 'Long/short equity', definition: 'Simultaneous long and short equity positions to express views and manage exposure.' },
          { term: 'Market-neutral', definition: 'A strategy targeting ~zero net market exposure; return from relative value, not direction.' },
          { term: 'Crowding', definition: 'Many managers holding the same positions, raising crash/liquidity risk if all exit.' },
          { term: 'Short squeeze', definition: 'A rapid price rise forcing short-sellers to cover, amplifying losses.' },
        ],
        examTips: [
          'Market-neutral ≈ zero beta; long/short retains net directional exposure.',
          'Crowding is a systemic risk particular to equity hedge strategies.',
        ],
      },
      {
        id: 'l3',
        title: 'Event-Driven Hedge Funds',
        summary: 'Merger arbitrage, distressed, and special situations.',
        estMinutes: 40,
        content: [
          '**Event-driven** strategies trade around corporate events. **Merger arbitrage** buys the target and (often) shorts the acquirer, profiting from the spread between deal price and market price, while bearing **deal break risk**.',
          '**Distressed / credit opportunities** buy cheap debt or equity of troubled issuers, betting on restructuring recovery. **Special situations** include spin-offs, recapitalizations, and activist campaigns.',
          'These strategies are **idiosyncratic** (low market correlation) but exposed to **event/timing risk**, **liquidity**, and **legal/regulatory** outcomes. Returns are less about market direction and more about deal completion and recovery values.',
        ],
        keyTerms: [
          { term: 'Merger arbitrage', definition: 'Trading the spread between a target’s market price and the announced deal price.' },
          { term: 'Deal break risk', definition: 'The risk a proposed merger fails, causing the spread to widen adversely.' },
          { term: 'Distressed investing', definition: 'Buying the cheap debt/equity of financially troubled firms ahead of restructuring.' },
          { term: 'Special situations', definition: 'Events like spin-offs, recaps, or activism that create mispricings.' },
        ],
        examTips: [
          'Merger arb return ≈ deal spread × probability of completion − break loss × break prob.',
          'Event-driven is idiosyncratic but event/timing and liquidity dependent.',
        ],
      },
      {
        id: 'l4',
        title: 'Relative Value Hedge Funds',
        summary: 'Fixed-income arbitrage, convertible arbitrage, and volatility trades.',
        estMinutes: 40,
        content: [
          '**Relative value** seeks to profit from pricing discrepancies between related securities while hedging broad market risk. **Fixed-income arbitrage** exploits yield-curve or spread anomalies (e.g., on-the-run/off-the-run Treasuries).',
          '**Convertible arbitrage** buys a convertible bond and shorts the underlying stock to isolate the bond’s cheap optionality; it is sensitive to **volatility**, **credit spreads**, and **financing**. **Volatility arbitrage** trades realized vs implied volatility.',
          'These strategies are often **highly leveraged** and **liquidity-sensitive**; they can show small steady gains interrupted by sharp losses when correlations break (e.g., 2008, 2020). They are **market-neutral-ish** but carry **residual basis risk**.',
        ],
        keyTerms: [
          { term: 'Convertible arbitrage', definition: 'Long convertible bond + short stock to capture cheap embedded optionality.' },
          { term: 'Basis risk', definition: 'The risk the hedge does not perfectly track the position, leaving residual exposure.' },
          { term: 'Relative value', definition: 'Profit from mispricings between related securities while hedging market risk.' },
          { term: 'Implied vs realized volatility', definition: 'Option-implied vs actually-realized vol; volatility arb trades the gap.' },
        ],
        examTips: [
          'Relative-value strategies are leverage-heavy and vulnerable when the basis widens.',
          'Convertible arb is long volatility (benefits when vol rises).',
        ],
      },
      {
        id: 'l5',
        title: 'Macro and Managed Futures Funds',
        summary: 'Global macro, systematic trend-following (CTAs), and their role.',
        estMinutes: 40,
        content: [
          '**Global macro** takes discretionary top-down bets on currencies, rates, commodities, and equities based on macroeconomic views. **Managed futures / CTAs** are typically **systematic, trend-following** programs trading liquid futures globally.',
          'Trend-following profits from **momentum** across markets and is historically **crisis-positive** (it tends to do well in equity selloffs), making it a popular **diversifier**. It is **long/short, multi-asset, and liquid**, with returns driven by capturing sustained trends.',
          'Risks: **whipsaw** in choppy, directionless markets; **model risk**; and **crowding** among trend-followers. Fees and **roll/term structure** effects also matter for futures-heavy strategies.',
        ],
        keyTerms: [
          { term: 'Managed futures / CTA', definition: 'Systematic programs trading liquid futures/forwards, often trend-following.' },
          { term: 'Trend-following', definition: 'A strategy buying assets in uptrends and selling those in downtrends; momentum-based.' },
          { term: 'Crisis-positive', definition: 'Tending to gain during broad market stress; a valued diversifier trait.' },
          { term: 'Whipsaw', definition: 'Quick reversals that cause a trend-follower to enter then exit at a loss.' },
        ],
        examTips: [
          'CTAs are liquid, multi-asset, and tend to be crisis-positive diversifiers.',
          'Their enemy is choppy, trendless markets (whipsaw).',
        ],
      },
    ],
    quiz: [
      { id: 'q1', question: 'The "high-water mark" in hedge fund fees:', options: ['Caps total losses', 'Prevents incentive fees until prior NAV peaks are recovered', 'Sets the management fee', 'Locks up capital'], correct: 1, explanation: 'A high-water mark means the manager earns performance fees only above the fund’s previous peak NAV.' },
      { id: 'q2', question: 'A market-neutral equity hedge fund targets:', options: ['Maximum market beta', 'Approximately zero net market exposure', 'Only long positions', 'No shorts allowed'], correct: 1, explanation: 'Market-neutral aims for ~zero net exposure; returns come from stock selection, not direction.' },
      { id: 'q3', question: 'Merger arbitrage primarily bears:', options: ['Interest-rate risk', 'Deal break risk', 'Currency risk only', 'Inflation risk'], correct: 1, explanation: 'The key risk is that the announced deal fails (deal break), widening the spread adversely.' },
      { id: 'q4', question: 'Convertible arbitrage is generally:', options: ['Short volatility', 'Long volatility', 'Market-direction dependent', 'Unhedged'], correct: 1, explanation: 'Long the cheap convertible option and short stock makes the trade long volatility.' },
      { id: 'q5', question: 'Managed futures / CTAs are often valued as portfolio diversifiers because they are:', options: ['Always positively correlated to equities', 'Crisis-positive (tend to gain in stress)', 'Unlevered', 'Illiquid'], correct: 1, explanation: 'Systematic trend-followers have historically performed well in stress, providing crisis-positive diversification.' },
      { id: 'q6', question: 'Relative-value strategies are especially vulnerable to:', options: ['Rising interest rates only', 'Basis widening / liquidity shocks', 'Dividend cuts', 'Election outcomes'], correct: 1, explanation: 'Highly leveraged relative-value trades suffer when the hedge basis widens or liquidity vanishes.' },
      { id: 'q7', question: 'Which is a classic hedge fund fee structure?', options: ['0 and 0', '2 and 20', '5 and 50', '1 and 100'], correct: 1, explanation: '“2 and 20” = ~2% management fee + ~20% performance fee is the classic model.' },
    ],
  },

  // --------------------------------------------------------------------------
  // CHAPTER 4 — PRIVATE EQUITY & PRIVATE DEBT
  // --------------------------------------------------------------------------
  {
    id: 'pepd',
    index: 4,
    title: 'Private Equity & Private Debt',
    subtitle: 'Venture, growth, buyout, private credit, and structuring',
    weight: 18,
    accent: '#ec4899',
    lectures: [
      {
        id: 'l1',
        title: 'Private Equity Investing (Overview)',
        summary: 'The PE lifecycle, value creation, and why private differs from public.',
        estMinutes: 40,
        content: [
          '**Private equity (PE)** invests in private companies (or takes public ones private) through **leverage and active ownership** to create value, then exit via **IPO, sale, or secondary**. Returns come from **revenue growth, margin expansion, deleveraging, and multiple expansion**.',
          'The **PE lifecycle**: raise fund → commit capital → **capital calls** as deals close → improve operations → exit → distribute proceeds. LPs commit capital up front but fund it over time via calls; **distributions are irregular**.',
          'PE is **illiquid** (10-year funds typical), uses **leverage** (magnifying returns and risk), and relies on **appraised NAVs** (smoothed). It targets **higher returns** than public equity for taking **illiquidity, leverage, and idiosyncratic** risk.',
        ],
        keyTerms: [
          { term: 'Private equity', definition: 'Investment in private companies via active ownership and leverage to create and realize value.' },
          { term: 'Value creation', definition: 'Drivers of PE returns: growth, margin, deleveraging, multiple expansion.' },
          { term: 'Capital call', definition: 'GP demand for LPs to fund committed capital as investments are made.' },
          { term: 'Exit', definition: 'Realizing gains via IPO, trade sale, or secondary transfer.' },
        ],
        examTips: [
          'PE return sources: growth + margins + deleveraging + multiple expansion.',
          'LPs commit then fund via capital calls; distributions are lumpy.',
        ],
      },
      {
        id: 'l2',
        title: 'Venture Capital & Growth Equity',
        summary: 'Early-stage VC, the power-law, and later-stage growth investing.',
        estMinutes: 40,
        content: [
          '**Venture capital (VC)** funds very early, high-growth, often pre-profit companies. Outcomes follow a **power law**: a few huge winners offset many total losses, so portfolio construction and **follow-on discipline** matter more than batting average.',
          'VC stages: **seed → early → later**. Valuations use **venture capital method** (terminal value ÷ required return, discounted) and **comparables**. **Down rounds** (lower subsequent valuations) signal stress; **unicorn** denotes >$1bn valuation.',
          '**Growth equity** sits between VC and buyout: profitable-but-faster-growing firms, minority stakes, less leverage. All private growth investing demands **illiquidity tolerance** and deep **due diligence** on teams and markets.',
        ],
        keyTerms: [
          { term: 'Venture capital method', definition: 'Valuing a start-up from an expected exit value discounted at a high required return.' },
          { term: 'Power law', definition: 'A few investments generate most of the portfolio’s returns; many fail.' },
          { term: 'Down round', definition: 'A financing at a lower valuation than the prior round.' },
          { term: 'Growth equity', definition: 'Minority investment in profitable, fast-growing firms; less leverage than buyout.' },
        ],
        examTips: [
          'VC returns are driven by outliers (power law), not averages.',
          'Growth equity = less leverage, more mature than VC, earlier than buyout.',
        ],
      },
      {
        id: 'l3',
        title: 'Buyout',
        summary: 'LBO mechanics, value creation through leverage, and returns.',
        estMinutes: 40,
        content: [
          'A **leveraged buyout (LBO)** acquires a company mostly with **debt** secured on the target’s cash flows/assets. Equity is a minority of total capital, so modest asset gains produce large **equity IRRs**. The **LBO model** projects levered FCF and exit multiple.',
          'Value creation in buyouts comes from **operational improvement**, **deleveraging** (paying down debt with FCF), and **multiple expansion** at exit. **Management incentives** (equity stakes) align interests; **covenant packages** protect lenders.',
          'Risks: **excessive leverage**, **cyclicality**, **refinancing**, and **integration/execution**. Returns depend on **entry price**, **leverage**, and **exit conditions** — the famous formula: equity return is amplified by **Assets/Equity**.',
        ],
        keyTerms: [
          { term: 'Leveraged buyout (LBO)', definition: 'Acquisition funded largely with debt on the target; equity provides the rest.' },
          { term: 'Equity IRR', definition: 'The return to the equity slice, amplified by leverage.' },
          { term: 'Deleveraging', definition: 'Using free cash flow to repay debt, increasing equity’s share of value.' },
          { term: 'Covenant', definition: 'A loan condition protecting lenders (e.g., leverage or interest-coverage tests).' },
        ],
        formulas: [
          { label: 'Equity return amplifier', expr: 'r_e ≈ (r_a − r_d) × (A / E) + r_d' },
        ],
        examTips: [
          'In an LBO, leverage multiplies equity returns both ways.',
          'Buyout value creation = operations + deleveraging + multiple expansion.',
        ],
      },
      {
        id: 'l4',
        title: 'Private Credit & Cash-Based Strategies',
        summary: 'Direct lending, mezzanine, and senior secured private debt.',
        estMinutes: 40,
        content: [
          '**Private credit** lends to companies outside public bond markets, filling the gap left by banks. **Direct lending** (unitranche/syndicated senior loans to middle-market firms) is the largest sub-strategy, offering **floating-rate** coupons and **seniority**.',
          '**Mezzanine** sits below senior debt and above equity, often with **warrants/equity kickers**; it earns higher coupons for subordination. **Cash-based** strategies are funded by the manager’s equity and lend directly, keeping the spread.',
          'Return drivers: **spread over base rate**, **fees (arrangement/exit)**, and **recoveries** in default. Risks: **credit/default**, **illiquidity**, **covenant-lite** erosion, and **leverage/refinancing**. Private credit is often **floating-rate**, giving some rate hedge.',
        ],
        keyTerms: [
          { term: 'Private credit', definition: 'Non-bank lending to companies, typically middle-market, outside public markets.' },
          { term: 'Direct lending', definition: 'Senior secured loans made directly to borrowers, often floating-rate.' },
          { term: 'Mezzanine', definition: 'Subordinated debt with equity kickers; between senior debt and equity.' },
          { term: 'Floating-rate', definition: 'Coupon tied to a base rate (e.g., SOFR) + spread; benefits when rates rise.' },
        ],
        examTips: [
          'Private credit is mostly floating-rate senior secured direct lending.',
          'Mezzanine = subordinated + warrants/equity kicker for extra return.',
        ],
      },
      {
        id: 'l5',
        title: 'Private Credit & Asset-Based Strategies',
        summary: 'Asset-backed lending, royalties, and structured private debt.',
        estMinutes: 35,
        content: [
          '**Asset-based lending (ABL)** is secured by specific collateral (receivables, inventory, equipment, real estate). **Receivables finance**, **inventory finance**, and **equipment leasing** are common. The lender’s protection is the **collateral value** and advance rates.',
          '**Royalty / revenue-based financing** takes a share of future revenue or royalties in exchange for capital — common in music, pharma, and brands. **Structured private debt** packages these cash flows, sometimes with **tranching**.',
          'Risk focuses on **collateral quality, advance rates, and recovery**. These strategies are less dependent on the borrower’s overall credit and more on the **asset’s cash flow**, offering diversification from cash-flow lending.',
        ],
        keyTerms: [
          { term: 'Asset-based lending', definition: 'Loans secured by specific balance-sheet collateral (AR, inventory, equipment).' },
          { term: 'Advance rate', definition: 'The % of collateral value a lender will lend against.' },
          { term: 'Royalty financing', definition: 'Capital repaid as a share of future revenue/royalties.' },
          { term: 'Receivables finance', definition: 'Lending against a company’s accounts receivable as collateral.' },
        ],
        examTips: [
          'ABL risk lives in collateral quality and advance rates, not just borrower credit.',
          'Royalty finance = get paid from future revenue streams.',
        ],
      },
      {
        id: 'l6',
        title: 'Credit Risk and Credit Derivatives',
        summary: 'Default probability, recovery, spreads, and CDS mechanics.',
        estMinutes: 40,
        content: [
          '**Credit risk** = **default probability × loss given default (LGD)**, where LGD = 1 − recovery rate. **Credit spreads** compensate for expected and unexpected loss plus liquidity. The **Merton model** links equity to a call on firm assets, implying default when assets fall below debt.',
          'A **Credit Default Swap (CDS)** is insurance on a credit: the buyer pays a periodic premium and receives the **notional minus recovery** on a credit event. CDS spreads approximate the market’s view of default risk. **CDO/structured credit** tranches redistribute default risk.',
          'In private debt, **covenants, security, and seniority** determine recovery. Understanding **expected loss**, **recovery rates**, and **spread decomposition** is essential for both public and private credit.',
        ],
        keyTerms: [
          { term: 'Loss Given Default (LGD)', definition: '1 − recovery rate; the proportion lost if default occurs.' },
          { term: 'Credit Default Swap (CDS)', definition: 'A contract insuring against a credit event; premium for protection.' },
          { term: 'Recovery rate', definition: 'The % of face value recovered after default.' },
          { term: 'Merton model', definition: 'Models equity as a call option on assets; default when assets < debt.' },
        ],
        formulas: [
          { label: 'Expected loss', expr: 'EL = PD × LGD = PD × (1 − Recovery)' },
        ],
        examTips: [
          'EL = Probability of Default × Loss Given Default.',
          'CDS premium ≈ market price of default risk; buyer receives (notional − recovery) on event.',
        ],
      },
      {
        id: 'l7',
        title: 'Insurance-Linked Strategies & Introduction to Structuring',
        summary: 'Cat bonds, ILS, and how risk is packaged and tranched.',
        estMinutes: 35,
        content: [
          '**Insurance-linked securities (ILS)** transfer insurance risk to capital markets. **Catastrophe bonds (cat bonds)** pay a high coupon but the principal is **forgiven** if a defined catastrophe (e.g., hurricane above a threshold) occurs — providing **uncorrelated** return to financial markets.',
          'Investors in ILS earn **premium** for bearing natural-catastrophe and mortality risk; correlations to equities/rates are low, making them attractive diversifiers. Risks: **model risk** (catastrophe modeling), **basis risk**, and **event clustering**.',
          '**Introduction to structuring**: pooling risks and **tranching** (senior/junior layers) reshapes risk/return for different investors. The same logic appears in **CDOs, CLOs, and securitizations** — core to later structured-products study.',
        ],
        keyTerms: [
          { term: 'Catastrophe bond (cat bond)', definition: 'A bond whose principal is forgiven on a defined catastrophe; high coupon, low correlation.' },
          { term: 'Insurance-linked security (ILS)', definition: 'Capital-market instruments that transfer insurance risk to investors.' },
          { term: 'Tranching', definition: 'Splitting pooled risk into senior/junior layers with different risk/return.' },
          { term: 'Basis risk', definition: 'Mismatch between the hedge/security and the actual risk being covered.' },
        ],
        examTips: [
          'Cat bonds give equity-like coupons but low correlation — great diversifiers.',
          'Tranching is the bridge from PE/private debt to structured products.',
        ],
      },
    ],
    quiz: [
      { id: 'q1', question: 'Primary PE value-creation drivers include all EXCEPT:', options: ['Revenue growth', 'Margin expansion', 'Deleveraging', 'Daily mark-to-market gains'], correct: 3, explanation: 'PE value comes from growth, margins, deleveraging, and multiple expansion — not daily marking (private assets are appraised).' },
      { id: 'q2', question: 'Venture capital returns are best characterized by:', options: ['A normal distribution', 'A power law (few big winners)', 'Zero variance', 'Government guarantees'], correct: 1, explanation: 'VC follows a power law: a handful of outsized winners drive the portfolio return.' },
      { id: 'q3', question: 'In an LBO, leverage primarily:', options: ['Reduces all risk', 'Amplifies equity returns both ways', 'Eliminates default risk', 'Lowers required return'], correct: 1, explanation: 'Debt amplifies equity IRR up and down; modest asset gains become large equity gains (and vice versa).' },
      { id: 'q4', question: 'Direct lending in private credit is typically:', options: ['Subordinated and fixed-rate', 'Senior secured and floating-rate', 'Unsecured and equity-like', 'Government-backed'], correct: 1, explanation: 'Direct lending is usually senior secured, floating-rate loans to middle-market firms.' },
      { id: 'q5', question: 'Expected loss equals:', options: ['PD + LGD', 'PD × LGD', 'PD − Recovery', 'Spread × Duration'], correct: 1, explanation: 'EL = Probability of Default × Loss Given Default = PD × (1 − Recovery).' },
      { id: 'q6', question: 'A cat bond’s principal is typically:', options: ['Always repaid', 'Forgiven on a defined catastrophe', 'Indexed to equity', 'Guaranteed by the government'], correct: 1, explanation: 'Cat bond principal is forgiven if the specified catastrophe occurs; investors earn a high coupon for that risk.' },
      { id: 'q7', question: 'Tranching in structured credit is used to:', options: ['Eliminate all risk', 'Reshape pooled risk into layers with different risk/return', 'Increase correlation', 'Avoid regulation'], correct: 1, explanation: 'Tranching splits pooled risk into senior/junior layers appealing to different risk appetites.' },
    ],
  },

  // --------------------------------------------------------------------------
  // CHAPTER 5 — DIGITAL ASSETS
  // --------------------------------------------------------------------------
  {
    id: 'digital',
    index: 5,
    title: 'Digital Assets',
    subtitle: 'Distributed ledger technology and allocating to cryptocurrencies',
    weight: 10,
    accent: '#06b6d4',
    lectures: [
      {
        id: 'l1',
        title: 'Distributed Ledger Technology',
        summary: 'Blockchains, consensus, tokens, and smart contracts.',
        estMinutes: 40,
        content: [
          'A **distributed ledger** is a database replicated across many nodes without a central authority. A **blockchain** chains cryptographically linked blocks; **consensus mechanisms** (Proof of Work, Proof of Stake) agree on the valid state without trust in any single party.',
          '**Cryptocurrencies** are native tokens used for payments/incentives; **tokens** can also represent assets, governance, or utility. **Smart contracts** are self-executing programs on a blockchain enabling **DeFi** (decentralized finance), **stablecoins**, and **tokenization** of real assets.',
          'Key properties: **decentralization**, **immutability**, **transparency**, and **programmability** — but also **scalability limits**, **energy use (PoW)**, **regulatory uncertainty**, **custody risk**, and **volatility**. **Tokenization** may bring traditional assets on-chain with fractional ownership.',
        ],
        keyTerms: [
          { term: 'Distributed ledger', definition: 'A shared, replicated database maintained across nodes without a central authority.' },
          { term: 'Consensus mechanism', definition: 'A protocol (PoW/PoS) by which decentralized nodes agree on the ledger state.' },
          { term: 'Smart contract', definition: 'Self-executing code on a blockchain that runs when conditions are met.' },
          { term: 'Tokenization', definition: 'Representing real or digital assets as tokens on a ledger.' },
          { term: 'Stablecoin', definition: 'A crypto token pegged to a reference (e.g., USD) to reduce volatility.' },
        ],
        examTips: [
          'DLT removes the need for a trusted central party via consensus.',
          'Benefits: decentralization/immutability/programmability; risks: scalability/regulation/custody.',
        ],
      },
      {
        id: 'l2',
        title: 'Allocating to Cryptocurrencies',
        summary: 'Return/risk profile, correlation, custody, and portfolio role.',
        estMinutes: 40,
        content: [
          'Crypto assets show **very high volatility**, **skew**, and **drawdowns**, with **low but shifting correlation** to traditional assets — sometimes rising in stress (contagion) and sometimes diversifying. They are **24/7, global, and bifurcated** across exchanges.',
          'For portfolios, the question is **size**: a **small strategic allocation** can improve the efficient frontier due to high expected return and imperfect correlation, but **tail risk and drawdowns** dominate. Approaches: **direct** coins, **funds/ETPs**, or **venture** in blockchain infra.',
          'Risks unique to crypto: **custody/key loss**, **exchange failure**, **regulatory bans**, **forks**, **smart-contract hacks**, and **valuation difficulty** (no cash flows). **Due diligence** emphasizes technology, tokenomics, liquidity, and legal clarity.',
        ],
        keyTerms: [
          { term: 'Tokenomics', definition: 'The supply, distribution, and incentive design of a crypto token.' },
          { term: 'Custody risk', definition: 'Risk of loss of private keys or failure of a custodian/exchange.' },
          { term: 'Fork', definition: 'A divergence in the blockchain protocol creating two chains/tokens.' },
          { term: 'Contagion', definition: 'Correlation rising in stress, reducing diversification when most needed.' },
        ],
        examTips: [
          'Crypto can help the frontier at small sizes but tail risk dominates.',
          'Unique risks: custody/keys, exchanges, regulation, forks, hacks.',
        ],
      },
    ],
    quiz: [
      { id: 'q1', question: 'A blockchain achieves agreement without a central authority via:', options: ['A single bank', 'A consensus mechanism', 'Government decree', 'Manual reconciliation'], correct: 1, explanation: 'Consensus mechanisms (PoW/PoS) let decentralized nodes agree on state without a trusted central party.' },
      { id: 'q2', question: 'A key benefit of distributed ledger technology is:', options: ['Central control', 'Decentralization and immutability', 'Zero energy use', 'No programming needed'], correct: 1, explanation: 'DLT offers decentralization, immutability, transparency, and programmability.' },
      { id: 'q3', question: 'Crypto assets are characterized by:', options: ['Low volatility', 'Very high volatility and drawdowns', 'Guaranteed returns', 'No correlation ever'], correct: 1, explanation: 'Crypto shows extreme volatility, skew, and deep drawdowns with correlation that can rise in stress.' },
      { id: 'q4', question: 'A stablecoin is designed to:', options: ['Maximize volatility', 'Peg to a reference asset to reduce volatility', 'Replace all fiat', 'Pay no yield'], correct: 1, explanation: 'Stablecoins peg to a reference (e.g., USD) to reduce volatility for payments/DeFi.' },
      { id: 'q5', question: 'A unique risk of holding crypto directly is:', options: ['Custody / private-key loss', 'Guaranteed insurance', 'Zero volatility', 'Central bank backing'], correct: 0, explanation: 'Loss of private keys or exchange failure can permanently lose funds — custody is a defining risk.' },
      { id: 'q6', question: 'Tokenization refers to:', options: ['Burning coins', 'Representing assets as on-chain tokens', 'Mining', 'Banning exchanges'], correct: 1, explanation: 'Tokenization represents real or digital assets as tokens, enabling fractional ownership on-chain.' },
    ],
  },

  // --------------------------------------------------------------------------
  // CHAPTER 6 — FUNDS OF FUNDS
  // --------------------------------------------------------------------------
  {
    id: 'fof',
    index: 6,
    title: 'Funds of Funds',
    subtitle: 'Multi-manager investing, access, diversification, and fee layers',
    weight: 8,
    accent: '#8b5cf6',
    lectures: [
      {
        id: 'l1',
        title: 'Funds of Funds',
        summary: 'How FoFs provide access, diversification, and due diligence.',
        estMinutes: 35,
        content: [
          'A **fund of funds (FoF)** invests in a portfolio of underlying funds (typically hedge funds or private funds) rather than directly in securities. It exists to provide **access** (to managers with high minimums), **diversification** across strategies/managers, and **professional due diligence**.',
          'Benefits: **dilution of idiosyncratic manager risk**, **scale/negotiating power**, **operational due diligence**, and **liquidity layering**. For smaller investors, a FoF is often the only practical way into top private/hedge strategies.',
          'The cost is **additional fees** (a second "2 and 20" layer → "fees on fees") and potential **style drift / overlap (crowding)** among managers. **Transparency** is lower (the FoF knows positions, not the end investor). Net-of-fee returns must clear both layers to beat direct investing.',
        ],
        keyTerms: [
          { term: 'Fund of funds (FoF)', definition: 'A fund that invests in a portfolio of other (often hedge/private) funds.' },
          { term: 'Fees on fees', definition: 'Paying the FoF’s fee on top of the underlying funds’ fees, compounding costs.' },
          { term: 'Operational due diligence', definition: 'Review of a manager’s custody, admin, audit, and controls — not just strategy.' },
          { term: 'Liquidity layering', definition: 'Structuring exposures so the aggregate portfolio meets an investor’s liquidity needs.' },
        ],
        examTips: [
          'FoF = access + diversification + DD, at the cost of an extra fee layer.',
          'Net returns must beat direct investing after BOTH fee layers.',
        ],
      },
      {
        id: 'l2',
        title: 'Selecting and Monitoring Managers',
        summary: 'Due diligence, monitoring, and the LP’s role.',
        estMinutes: 30,
        content: [
          'Manager selection combines **investment due diligence** (strategy, edge,capacity, track record) and **operational due diligence** (people, process, custody, technology, valuation, compliance). **Capacity** matters: a strategy that takes too much capital loses its edge.',
          'Ongoing **monitoring** tracks performance attribution, risk exposures, liquidity, and **drawdowns** versus mandate. LPs should understand the **limited partnership agreement (LPA)** terms: fees, gates, side pockets, and reporting.',
          'For the exam, the key trade-off is **access/cost/transparency**: FoFs and managed accounts improve access and oversight but add fees and may reduce transparency to the underlying positions.',
        ],
        keyTerms: [
          { term: 'Capacity', definition: 'The amount of capital a strategy can absorb before its edge degrades.' },
          { term: 'Side pocket', definition: 'A segregated account for illiquid/hard-to-value holdings, separate from the main fund.' },
          { term: 'Limited Partnership Agreement (LPA)', definition: 'The governing contract setting fees, terms, and LP/GP rights.' },
          { term: 'Managed account', definition: 'An investor-controlled account holding the strategy’s positions directly, boosting transparency.' },
        ],
        examTips: [
          'Both investment AND operational DD matter; capacity limits a strategy’s scalability.',
          'Managed accounts increase transparency vs commingled FoF structures.',
        ],
      },
    ],
    quiz: [
      { id: 'q1', question: 'A primary benefit of a fund of funds is:', options: ['Eliminating all fees', 'Access to managers with high minimums and diversification', 'Guaranteed outperformance', 'Full transparency to underlying positions'], correct: 1, explanation: 'FoFs mainly provide access, diversification, and professional due diligence for investors who couldn’t otherwise invest.' },
      { id: 'q2', question: 'The main drawback of a FoF is:', options: ['No diversification', 'An additional fee layer ("fees on fees")', 'Too much transparency', 'Zero due diligence'], correct: 1, explanation: 'FoFs charge their own fee on top of underlying fund fees, compounding costs.' },
      { id: 'q3', question: '"Capacity" of a strategy refers to:', options: ['Its historical return', 'How much capital it can absorb before its edge degrades', 'Its liquidity', 'Its fee level'], correct: 1, explanation: 'Capacity is the capital a strategy can take before crowding/illiquidity erodes its advantage.' },
      { id: 'q4', question: 'A side pocket is used to:', options: ['Hide fees', 'Segregate illiquid/hard-to-value holdings', 'Increase leverage', 'Avoid taxes'], correct: 1, explanation: 'Side pockets separate illiquid or hard-to-value assets from the main fund NAV.' },
      { id: 'q5', question: 'A managed account improves:', options: ['Capacity', 'Transparency (investor controls the positions)', 'Guaranteed returns', 'Regulatory immunity'], correct: 1, explanation: 'In a managed account the investor holds positions directly, increasing transparency vs a commingled fund.' },
      { id: 'q6', question: 'Operational due diligence focuses on:', options: ['Only past returns', 'Custody, admin, audit, controls, and valuation', 'Marketing materials', 'The fund’s logo'], correct: 1, explanation: 'Operational DD reviews people, process, custody, technology, valuation, and compliance — not just performance.' },
    ],
  },

  // --------------------------------------------------------------------------
  // CHAPTER 7 — ETHICS & PROFESSIONAL STANDARDS
  // --------------------------------------------------------------------------
  {
    id: 'ethics',
    index: 7,
    title: 'Ethics & Professional Standards',
    subtitle: 'CAIA Ethical Principles, professionalism, and fiduciary duties',
    weight: 16,
    accent: '#ef4444',
    lectures: [
      {
        id: 'l1',
        title: 'Ethics & the CAIA Ethical Principles',
        summary: 'The principles, the framework for ethical decision-making.',
        estMinutes: 40,
        content: [
          'The **CAIA Ethical Principles** set the standard for integrity, objectivity, and professionalism in alternatives. Ethics is not just compliance — it is the foundation of **trust** that the whole alternatives industry depends on, especially given limited transparency and retail access.',
          'The principles emphasize: **act with integrity**, **put client interests first**, **exercise diligence and independence**, **avoid conflicts of interest**, and **maintain and improve competence**. When rules are silent, apply the **ethical decision-making framework**: identify, consider stakeholders, weigh, act, and reflect.',
          'Common ethical pitfalls in alternatives: **misrepresenting track records**, **cherry-picking** results, **hidden fees/side arrangements**, **illiquid-asset marking**, and **conflicts** between GP and LP. **Full, fair disclosure** is the recurring remedy.',
        ],
        keyTerms: [
          { term: 'CAIA Ethical Principles', definition: 'The professional conduct standards for CAIA members: integrity, objectivity, diligence, client-first, competence.' },
          { term: 'Conflict of interest', definition: 'A situation where personal/professional interests could compromise impartial judgment.' },
          { term: 'Material non-public information', definition: 'Price-sensitive info not yet public; trading on it is prohibited.' },
          { term: 'Ethical decision-making framework', definition: 'A structured process: identify, consider, decide, act, and review.' },
        ],
        examTips: [
          'When rules are silent, use the ethical framework and disclose, disclose, disclose.',
          'Trust/transparency is the industry’s core ethical concern in illiquid markets.',
        ],
      },
      {
        id: 'l2',
        title: 'Professionalism and Fiduciary Responsibilities',
        summary: 'Fiduciary duty, suitability, and the LP–GP duty of loyalty.',
        estMinutes: 40,
        content: [
          'A **fiduciary** must act in the **best interest of the client/beneficiary**, with **duty of loyalty** (no self-dealing) and **duty of care** (reasonable skill). GPs owe LPs fiduciary duties; advisors owe clients **suitability** and **know-your-client** obligations.',
          '**Suitability** means recommending investments consistent with the client’s **objectives, risk tolerance, liquidity needs, and constraints**. **Fair dealing** requires treating clients equitably, not favoring some with better prices or access.',
          '**Market integrity** principles prohibit **manipulation**, trading on **material non-public information**, and **misrepresentation**. Record-keeping, **conflicts policies**, and **whistleblower** protection support an ethical culture. Sanctions for breaches range from censure to charter revocation.',
        ],
        keyTerms: [
          { term: 'Fiduciary duty', definition: 'A legal/ethical obligation to act in another’s best interest (loyalty + care).' },
          { term: 'Duty of loyalty', definition: 'Acting solely for the beneficiary’s benefit, avoiding self-dealing and conflicts.' },
          { term: 'Suitability', definition: 'Recommending investments matching the client’s profile and constraints.' },
          { term: 'Fair dealing', definition: 'Equitable treatment of all clients in allocations, prices, and access.' },
          { term: 'Know-your-client (KYC)', definition: 'Understanding a client’s financial situation, goals, and risk tolerance.' },
        ],
        examTips: [
          'Fiduciary = loyalty + care; GP owes LPs, advisor owes clients suitability.',
          'Fair dealing = equitable treatment; no favouring select clients.',
        ],
      },
    ],
    quiz: [
      { id: 'q1', question: 'A fiduciary’s core obligations are:', options: ['Loyalty and care', 'Profit and secrecy', 'Speed and leverage', 'Marketing and sales'], correct: 0, explanation: 'Fiduciaries owe a duty of loyalty (no self-dealing) and a duty of care (reasonable skill) to the beneficiary.' },
      { id: 'q2', question: 'Suitability requires recommendations consistent with the client’s:', options: ['Broker’s bonus', 'Objectives, risk tolerance, and liquidity needs', 'Last trade only', 'Market mood'], correct: 1, explanation: 'Suitability matches investments to the client’s goals, risk tolerance, and constraints via KYC.' },
      { id: 'q3', question: 'The recurring ethical remedy emphasized in alternatives is:', options: ['Silence', 'Full and fair disclosure', 'Hidden fees', 'Cherry-picking'], correct: 1, explanation: 'Because alternatives are opaque, full and fair disclosure is the central ethical safeguard.' },
      { id: 'q4', question: 'Trading on material non-public information is:', options: ['Encouraged', 'Prohibited (market manipulation/abuse)', 'A fiduciary duty', 'Always legal'], correct: 1, explanation: 'Using material non-public information to trade violates market-integrity principles.' },
      { id: 'q5', question: 'Fair dealing means:', options: ['Favoring the largest client', 'Equitable treatment of all clients', 'Hiding conflicts', 'Charging the most fees'], correct: 1, explanation: 'Fair dealing requires treating clients equitably in allocations, prices, and access.' },
      { id: 'q6', question: 'The CAIA Ethical Principles emphasize all EXCEPT:', options: ['Integrity', 'Client interests first', 'Self-dealing', 'Diligence and independence'], correct: 2, explanation: 'Self-dealing conflicts with the principles; loyalty to the client and avoidance of conflicts are required.' },
      { id: 'q7', question: 'When formal rules are silent, the guidance is to:', options: ['Do whatever is profitable', 'Apply the ethical decision-making framework and disclose', 'Ignore the situation', 'Follow the broker'], correct: 1, explanation: 'Use the ethical framework (identify, consider, decide, act, review) and prioritize transparency.' },
    ],
  },
]

export const DEFAULT_EXAM_DATE = '2027-04-15' // mid-April target
