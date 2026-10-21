Feature: Capability lifecycle (vertical slice)
  The full VERGE journey: novel task → solve → compile → verify → admit →
  qualify → authorize → reuse with zero LLM regeneration.

  Scenario: Novel task becomes a reusable verified capability
    Given an empty capability registry
    And a task of family "data.string.normalize_email_list" with input emails ["  Alice@Example.COM ", "bob@example.com"]
    When the task is submitted to the engine
    Then the submission status is "ok"
    And the output matches the family reference
    And exactly 1 LLM call was charged
    When an identical task is submitted again
    Then the submission status is "ok"
    And the output matches the family reference
    And no additional LLM call was charged
    And the registry holds 1 authorized capability for the family signature

  Scenario: Invalid interface is rejected at the door
    Given an empty capability registry
    And a task violating the verge.task contract
    When the task is submitted to the engine
    Then the submission is rejected with a contract violation
    And no LLM call was charged

  Scenario: Costs are recorded for every pipeline phase
    Given an empty capability registry
    And a task of family "data.list.sort_words" with input words ["  banana", "apple"]
    When the task is submitted to the engine
    Then the cost ledger records at least the components "classify", "llm_solve", "compile", "verify", "execute"
    And a cost per verified task figure is available
