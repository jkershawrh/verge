Feature: Cross-backend capability transfer
  A capability qualified by one backend is reused by another without the
  original reasoning trace (E8 mechanism).

  Scenario: Alpha's capability is reused by beta without the trace
    Given an engine where backend alpha has an authorized capability for "data.string.upper_join"
    When backend beta handles a task of that family
    Then beta retrieves the capability from the registry
    And executes it without regenerating an implementation
    And the output matches the family reference
    And zero LLM calls are charged to beta for the execution
