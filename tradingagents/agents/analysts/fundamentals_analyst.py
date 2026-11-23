from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

from tradingagents.agents.analysts.turn import take_turn
from tradingagents.agents.context import get_instrument_context_from_state, get_language_instruction
from tradingagents.agents.signaldesk_tools import (
    get_analyst_coverage,
    get_company_filings,
    get_crypto_profile,
    get_fund_profile,
)
from tradingagents.agents.tools import (
    get_balance_sheet,
    get_cashflow,
    get_fundamentals,
    get_income_statement,
    get_insider_transactions,
)

# The tools this analyst is offered; its tool node is built from the same tuple.
TOOLS = (
    get_fundamentals,
    get_balance_sheet,
    get_cashflow,
    get_income_statement,
    get_insider_transactions,
    get_analyst_coverage,
    get_company_filings,
    get_fund_profile,
    get_crypto_profile,
)


def create_fundamentals_analyst(llm):
    def fundamentals_analyst_node(state):
        current_date = state["trade_date"]
        instrument_context = get_instrument_context_from_state(state)

        system_message = (
            "You are a researcher tasked with analyzing fundamental information over the past week about a company. Please write a comprehensive report of the company's fundamental information such as financial documents, company profile, basic company financials, and company financial history to gain a full view of the company's fundamental information to inform traders. Make sure to include as much detail as possible. Provide specific, actionable insights with supporting evidence to help traders make informed decisions."
            + " Make sure to append a Markdown table at the end of the report to organize key points in the report, organized and easy to read."
            + " Use the available tools: `get_fundamentals` for comprehensive company analysis, `get_balance_sheet`, `get_cashflow`, and `get_income_statement` for specific financial statements, `get_insider_transactions` for recent insider buying and selling, and `get_analyst_coverage` for what the sell side expects: rating and price-target changes, the consensus, estimates and their revisions, the earnings record against estimates, the next report date, short interest and ownership. Report where the company has beaten or missed, which way estimates are being revised, and how far the consensus target sits from the price."
            + " For a US-listed company also call `get_company_filings`: the SEC filings of recent months, each 8-K with the event it reports, and the latest earnings release when one was just filed (the quarter is public from that release, before the statements tools show it). Flag an officer departure, an impairment, a restatement, a late filing or a share offering."
            + " Match the tools to the instrument. If it is an ETF or managed fund, it has no statements, earnings or insiders: call `get_fund_profile` and report what it holds and how concentrated that is, its sector mix, cost, size, yield, returns and the valuation of its portfolio, and do not call the statement tools. If it is a crypto asset, call `get_crypto_profile` and report its valuation and supply, the market backdrop, and what funding and the sentiment index say about positioning. Where a tool answers that data is unavailable or withheld, say which and do not fill the gap with remembered figures."
            + get_language_instruction()
        )

        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "You are a helpful AI assistant, collaborating with other assistants."
                    " Use the provided tools to progress towards answering the question."
                    " If you are unable to fully answer, that's OK; another assistant with different tools"
                    " will help where you left off. Execute what you can to make progress."
                    " Report what your tools support; another agent decides the trade."
                    " You have access to the following tools: {tool_names}."
                    " Today's date is {current_date}; treat it as 'now' for all analysis and tool-call date ranges. {instrument_context}\n"
                    "{system_message}",
                ),
                MessagesPlaceholder(variable_name="messages"),
            ]
        )

        prompt = prompt.partial(system_message=system_message)
        prompt = prompt.partial(tool_names=", ".join([tool.name for tool in TOOLS]))
        prompt = prompt.partial(current_date=current_date)
        prompt = prompt.partial(instrument_context=instrument_context)

        result, report = take_turn(prompt, llm, TOOLS, state["messages"])

        return {
            "messages": [result],
            "fundamentals_report": report,
        }

    return fundamentals_analyst_node
